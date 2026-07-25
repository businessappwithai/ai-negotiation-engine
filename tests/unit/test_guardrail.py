from datetime import timedelta
from decimal import Decimal

from packages.domain.models import MandateStatus, Offer, TermType
from packages.domain.session import NegotiationSession
from packages.identity.machine import InMemoryIdentityService
from services.decision.contracts import Decision, DecisionAction
from services.guardrail.service import GuardrailService
from services.orchestrator.repository import InMemoryRepository
from tests.helpers import FIXED_NOW, fixed_now, make_mandate, make_supplier

D = Decimal

IN_SPACE = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(60),
                        TermType.EARLY_PAY_DISCOUNT_PCT: D("1.0")})
OUT_OF_SPACE = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(90),
                            TermType.EARLY_PAY_DISCOUNT_PCT: D("1.0")})


def make_service(repo=None):
    identity_service = InMemoryIdentityService(now_fn=fixed_now)
    repo = repo or InMemoryRepository()
    return identity_service, repo, GuardrailService(
        identity_service, repo, today_fn=lambda: FIXED_NOW.date())


def make_session() -> NegotiationSession:
    return NegotiationSession(
        id="sess-x", mandate_id="mand-1", supplier_id="sup-1",
        created_at=FIXED_NOW, deadline=FIXED_NOW + timedelta(days=14))


def issued_mandate(identity_service, scope=D(0), **kwargs):
    identity = identity_service.issue(
        "tenant-1",
        [make_mandate().kind],
        scope)
    return make_mandate(agent_identity=identity.id, **kwargs)


async def test_valid_meso_passes():
    ids, repo, svc = make_service()
    mandate = issued_mandate(ids)
    decision = Decision(action=DecisionAction.PROPOSE_MESO, offers=[IN_SPACE])
    verdict = await svc.check(mandate, make_session(), decision)
    assert verdict.ok, verdict.failed_checks


async def test_out_of_space_offer_blocked():
    ids, repo, svc = make_service()
    mandate = issued_mandate(ids)
    decision = Decision(action=DecisionAction.PROPOSE_MESO, offers=[OUT_OF_SPACE])
    verdict = await svc.check(mandate, make_session(), decision)
    assert not verdict.ok
    assert "offer_out_of_space" in verdict.failed_checks


async def test_inactive_mandate_blocked():
    ids, repo, svc = make_service()
    mandate = issued_mandate(ids, status=MandateStatus.PAUSED)
    decision = Decision(action=DecisionAction.ACCEPT, offers=[IN_SPACE])
    verdict = await svc.check(mandate, make_session(), decision)
    assert "mandate_not_active" in verdict.failed_checks


async def test_unknown_identity_blocked():
    _, repo, svc = make_service()
    mandate = make_mandate(agent_identity="mid-forged")
    decision = Decision(action=DecisionAction.ACCEPT, offers=[IN_SPACE])
    verdict = await svc.check(mandate, make_session(), decision)
    assert "invalid_machine_identity" in verdict.failed_checks


async def test_concession_retraction_blocked():
    ids, repo, svc = make_service()
    mandate = issued_mandate(ids)
    session = make_session()
    generous = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(45),
                            TermType.EARLY_PAY_DISCOUNT_PCT: D("1.5")})
    session.offers_made = [generous]
    # new package demands MORE utility for us than what's already on the table
    greedy = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(75),
                          TermType.EARLY_PAY_DISCOUNT_PCT: D("0.0")})
    decision = Decision(action=DecisionAction.PROPOSE_MESO, offers=[greedy])
    verdict = await svc.check(mandate, session, decision)
    assert "concession_retraction" in verdict.failed_checks


async def test_escalation_always_allowed_even_with_broken_mandate():
    _, repo, svc = make_service()
    mandate = make_mandate(agent_identity="mid-forged",
                           status=MandateStatus.CANCELLED)
    decision = Decision(action=DecisionAction.ESCALATE,
                        escalation_reason="anything")
    assert (await svc.check(mandate, make_session(), decision)).ok


async def test_spend_scope_exceeded_blocked():
    ids, repo, svc = make_service()
    await repo.save_supplier(make_supplier())  # annual_spend=250000
    mandate = issued_mandate(ids, scope=D(1000))  # far below the supplier's spend
    decision = Decision(action=DecisionAction.ACCEPT, offers=[IN_SPACE])
    verdict = await svc.check(mandate, make_session(), decision)
    assert "spend_scope_exceeded" in verdict.failed_checks


async def test_spend_scope_within_bounds_passes():
    ids, repo, svc = make_service()
    await repo.save_supplier(make_supplier())  # annual_spend=250000
    mandate = issued_mandate(ids, scope=D(1_000_000))
    decision = Decision(action=DecisionAction.ACCEPT, offers=[IN_SPACE])
    verdict = await svc.check(mandate, make_session(), decision)
    assert verdict.ok, verdict.failed_checks
