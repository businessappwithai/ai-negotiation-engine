"""SignatureCompleted → ERP/P2P write-back (architecture §10)."""
from __future__ import annotations

from packages.connectors.base import ProcurementConnector
from packages.domain.models import TermType
from packages.events.bus import EventBus
from packages.events.types import (ErpWritebackConfirmed, ErpWritebackFailed,
                                   SignatureCompleted)
from services.orchestrator.repository import Repository


class ErpWritebackWorker:
    def __init__(self, connector: ProcurementConnector, repo: Repository,
                 bus: EventBus) -> None:
        self._connector = connector
        self._repo = repo
        self._bus = bus

    async def handle(self, event: SignatureCompleted) -> None:
        assert event.session_id is not None
        try:
            session = await self._repo.load(event.session_id)
            mandate = await self._repo.load_mandate(session.mandate_id)
            if session.agreed_offer is None:
                raise RuntimeError("no agreed offer on signed session")

            change_id = "N/A"
            terms_days = session.agreed_offer.terms.get(TermType.PAYMENT_TERMS_DAYS)
            if terms_days is not None:
                change_id = await self._connector.update_payment_terms(
                    tenant_id=mandate.tenant_id,
                    supplier_id=session.supplier_id,
                    new_terms_days=int(terms_days),
                    contract_ref=event.envelope_id,
                )
            await self._connector.attach_contract_document(
                tenant_id=mandate.tenant_id,
                contract_ref=event.envelope_id,
                document_uri=event.document_uri,
            )
            await self._bus.publish(ErpWritebackConfirmed(
                session_id=event.session_id, tenant_id=event.tenant_id,
                change_document_id=change_id))
        except Exception as exc:  # noqa: BLE001 — surfaced to review queue
            await self._bus.publish(ErpWritebackFailed(
                session_id=event.session_id, tenant_id=event.tenant_id,
                error=str(exc)))
