from datetime import date
from decimal import Decimal

from packages.domain.models import TermType
from packages.events.bus import InMemoryEventBus
from packages.events.types import (AgreementReached, ContractGenerated,
                                   ErpWritebackConfirmed, ErpWritebackFailed,
                                   SessionCreated, SignatureCompleted,
                                   SignatureRequested, SupplierVerificationFailed,
                                   SupplierVerified)
from packages.connectors.fake import FakeProcurementConnector
from services import paths
from services.automation.store import LocalDocumentStore
from services.automation.workers.contract_generator import ContractGeneratorWorker
from services.automation.workers.erp_writeback import ErpWritebackWorker
from services.automation.workers.signature_router import (FakeESignAdapter,
                                                          SignatureRouterWorker)
from services.automation.workers.supplier_verifier import SupplierVerifierWorker
from services.orchestrator.repository import InMemoryRepository
from tests.helpers import FIXED_NOW, make_supplier

D = Decimal


def make_agreement_event(**overrides) -> AgreementReached:
    defaults = dict(
        session_id="sess-1", tenant_id="tenant-1", mandate_id="mand-1",
        supplier_id="sup-1",
        agreed_offer_terms={TermType.PAYMENT_TERMS_DAYS: D(60),
                            TermType.EARLY_PAY_DISCOUNT_PCT: D("1.0")},
    )
    defaults.update(overrides)
    terms = defaults.pop("agreed_offer_terms")
    from packages.domain.models import Offer
    return AgreementReached(
        session_id=defaults["session_id"], tenant_id=defaults["tenant_id"],
        mandate_id=defaults["mandate_id"], supplier_id=defaults["supplier_id"],
        agreed_offer=Offer(terms=terms),
        offer_hash=Offer(terms=terms).stable_hash(),
        contract_template="payment_terms_amendment_v2.md",
        supplier_snapshot=make_supplier(defaults["supplier_id"]).model_dump(mode="json"),
        effective_date=date(2026, 8, 1),
    )


# -- ContractGeneratorWorker ---------------------------------------------------


async def test_contract_generator_creates_document_and_publishes(tmp_path):
    store = LocalDocumentStore(tmp_path)
    bus = InMemoryEventBus()
    worker = ContractGeneratorWorker(store, paths.TEMPLATES_DIR, bus)
    event = make_agreement_event()

    await worker.handle(event)

    generated = [e for e in bus.published if isinstance(e, ContractGenerated)]
    assert len(generated) == 1
    assert generated[0].offer_hash == event.offer_hash
    assert store.find(event.session_id, event.offer_hash) is not None


async def test_contract_generator_redelivery_is_idempotent(tmp_path):
    store = LocalDocumentStore(tmp_path)
    bus = InMemoryEventBus()
    worker = ContractGeneratorWorker(store, paths.TEMPLATES_DIR, bus)
    event = make_agreement_event()

    await worker.handle(event)
    await worker.handle(event)  # redelivery of the same event

    generated = [e for e in bus.published if isinstance(e, ContractGenerated)]
    assert len(generated) == 2
    assert generated[0].document_uri == generated[1].document_uri
    assert generated[0].document_sha256 == generated[1].document_sha256


# -- ErpWritebackWorker ----------------------------------------------------------


async def make_signed_session_repo(agreed_offer=True):
    from packages.domain.session import NegotiationSession
    from datetime import timedelta
    repo = InMemoryRepository()
    from tests.helpers import make_mandate
    mandate = make_mandate()
    await repo.save_mandate(mandate)
    from packages.domain.models import Offer
    session = NegotiationSession(
        id="sess-1", mandate_id=mandate.id, supplier_id="sup-1",
        created_at=FIXED_NOW, deadline=FIXED_NOW + timedelta(days=1),
        agreed_offer=(Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(60),
                                   TermType.EARLY_PAY_DISCOUNT_PCT: D("1.0")})
                     if agreed_offer else None),
    )
    await repo.save(session)
    return repo, mandate, session


async def test_erp_writeback_success_publishes_confirmed():
    repo, mandate, session = await make_signed_session_repo()
    connector = FakeProcurementConnector()
    bus = InMemoryEventBus()
    worker = ErpWritebackWorker(connector, repo, bus)

    await worker.handle(SignatureCompleted(
        session_id=session.id, tenant_id="tenant-1",
        envelope_id="ENV-1", document_uri="file:///doc.md"))

    assert any(isinstance(e, ErpWritebackConfirmed) for e in bus.published)
    assert connector.payment_term_updates[0]["new_terms_days"] == 60


async def test_erp_writeback_connector_failure_publishes_failed():
    repo, mandate, session = await make_signed_session_repo()

    class BrokenConnector(FakeProcurementConnector):
        async def update_payment_terms(self, *a, **kw):
            raise RuntimeError("vendor API down")

    bus = InMemoryEventBus()
    worker = ErpWritebackWorker(BrokenConnector(), repo, bus)

    await worker.handle(SignatureCompleted(
        session_id=session.id, tenant_id="tenant-1",
        envelope_id="ENV-1", document_uri="file:///doc.md"))

    failed = [e for e in bus.published if isinstance(e, ErpWritebackFailed)]
    assert len(failed) == 1
    assert "vendor API down" in failed[0].error
    assert not any(isinstance(e, ErpWritebackConfirmed) for e in bus.published)


async def test_erp_writeback_no_agreed_offer_publishes_failed():
    repo, mandate, session = await make_signed_session_repo(agreed_offer=False)
    connector = FakeProcurementConnector()
    bus = InMemoryEventBus()
    worker = ErpWritebackWorker(connector, repo, bus)

    await worker.handle(SignatureCompleted(
        session_id=session.id, tenant_id="tenant-1",
        envelope_id="ENV-1", document_uri="file:///doc.md"))

    failed = [e for e in bus.published if isinstance(e, ErpWritebackFailed)]
    assert len(failed) == 1
    assert "no agreed offer" in failed[0].error


# -- SignatureRouterWorker --------------------------------------------------------


async def test_signature_router_requests_without_auto_complete():
    bus = InMemoryEventBus()
    worker = SignatureRouterWorker(FakeESignAdapter(), bus, auto_complete=False)

    await worker.handle(ContractGenerated(
        session_id="sess-1", tenant_id="tenant-1",
        document_uri="file:///doc.md", document_sha256="abc", offer_hash="h"))

    assert any(isinstance(e, SignatureRequested) for e in bus.published)
    assert not any(isinstance(e, SignatureCompleted) for e in bus.published)


async def test_signature_router_auto_complete_also_signs():
    bus = InMemoryEventBus()
    worker = SignatureRouterWorker(FakeESignAdapter(), bus, auto_complete=True)

    await worker.handle(ContractGenerated(
        session_id="sess-1", tenant_id="tenant-1",
        document_uri="file:///doc.md", document_sha256="abc", offer_hash="h"))

    assert any(isinstance(e, SignatureRequested) for e in bus.published)
    assert any(isinstance(e, SignatureCompleted) for e in bus.published)


# -- SupplierVerifierWorker -------------------------------------------------------


async def test_supplier_verifier_risk_flags_fail_verification():
    repo = InMemoryRepository()
    supplier = make_supplier()
    supplier.risk_flags = ["sanctions_hit"]
    await repo.save_supplier(supplier)
    bus = InMemoryEventBus()
    worker = SupplierVerifierWorker(repo, bus)

    await worker.handle(SessionCreated(
        session_id="sess-1", tenant_id="tenant-1",
        mandate_id="mand-1", supplier_id=supplier.id))

    failed = [e for e in bus.published if isinstance(e, SupplierVerificationFailed)]
    assert len(failed) == 1
    assert "sanctions_hit" in failed[0].reason


async def test_supplier_verifier_no_verified_contact_fails():
    repo = InMemoryRepository()
    supplier = make_supplier()
    for c in supplier.contacts:
        c.verified = False
    await repo.save_supplier(supplier)
    bus = InMemoryEventBus()
    worker = SupplierVerifierWorker(repo, bus)

    await worker.handle(SessionCreated(
        session_id="sess-1", tenant_id="tenant-1",
        mandate_id="mand-1", supplier_id=supplier.id))

    assert any(isinstance(e, SupplierVerificationFailed) for e in bus.published)


async def test_supplier_verifier_clean_supplier_passes():
    repo = InMemoryRepository()
    supplier = make_supplier()  # has a verified contact, no risk flags
    await repo.save_supplier(supplier)
    bus = InMemoryEventBus()
    worker = SupplierVerifierWorker(repo, bus)

    await worker.handle(SessionCreated(
        session_id="sess-1", tenant_id="tenant-1",
        mandate_id="mand-1", supplier_id=supplier.id))

    assert any(isinstance(e, SupplierVerified) for e in bus.published)
    assert not any(isinstance(e, SupplierVerificationFailed) for e in bus.published)
