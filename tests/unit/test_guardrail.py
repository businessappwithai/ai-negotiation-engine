from datetime import timedelta
from decimal import Decimal

from packages.domain.models import MandateStatus, Offer, TermType
from packages.domain.session import NegotiationSession
from packages.identity.machine import InMemoryIdentityService
from services.decision.contracts import Decision, DecisionAction
from services.guardrail.service import GuardrailService
from tests.helpers import FIXED_NOW, fixed_now, make_mandate

D = Decimal

IN_SPACE = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(60),
                        TermType.EARLY_PAY_DISCOUNT_PCT: D("1.0")})
OUT_OF_SPACE = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(90),
                            TermType.EARLY_PAY_DISCOUNT_PCT: D("1.0")})


def make_service():
    identity_service = InMemoryIdentityService(now_fn=fixed_now)
    return identity_service, GuardrailService(
        identity_service, today_fn=lambda: FIXED_NOW.date())


def make_session() -> NegotiationSession:
    return NegotiationSession(
        id="sess-x", mandate_id="mand-1", supplier_id="sup-1",
        created_at=FIXED_NOW, deadline=FIXED_NOW + timedelta(days=14))


def issued_mandate(identity_service, **kwargs):
    identity = identity_service.issue(
        "tenant-1",
        [make_mandate().kind],
        D(0))
    return make_mandate(agent_identity=identity.id, **kwargs)


def test_valid_meso_passes():
    ids, svc = make_service()
    mandate = issued_mandate(ids)
    decision = Decision(action=DecisionAction.PROPOSE_MESO, offers=[IN_SPACE])
    verdict = svc.check(mandate, make_session(), decision)
    assert verdict.ok, verdict.failed_checks


def test_out_of_space_offer_blocked():
    ids, svc = make_service()
    mandate = issued_mandate(ids)
    decision = Decision(action=DecisionAction.PROPOSE_MESO, offers=[OUT_OF_SPACE])
    verdict = svc.check(mandate, make_session(), decision)
    assert not verdict.ok
    assert "offer_out_of_space" in verdict.failed_checks


def test_inactive_mandate_blocked():
    ids, svc = make_service()
    mandate = issued_mandate(ids, status=MandateStatus.PAUSED)
    decision = Decision(action=DecisionAction.ACCEPT, offers=[IN_SPACE])
    verdict = svc.check(mandate, make_session(), decision)
    assert "mandate_not_active" in verdict.failed_checks


def test_unknown_identity_blocked():
    _, svc = make_service()
    mandate = make_mandate(agent_identity="mid-forged")
    decision = Decision(action=DecisionAction.ACCEPT, offers=[IN_SPACE])
    verdict = svc.check(mandate, make_session(), decision)
    assert "invalid_machine_identity" in verdict.failed_checks


def test_concession_retraction_blocked():
    ids, svc = make_service()
    mandate = issued_mandate(ids)
    session = make_session()
    generous = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(45),
                            TermType.EARLY_PAY_DISCOUNT_PCT: D("1.5")})
    session.offers_made = [generous]
    # new package demands MORE utility for us than what's already on the table
    greedy = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(75),
                          TermType.EARLY_PAY_DISCOUNT_PCT: D("0.0")})
    decision = Decision(action=DecisionAction.PROPOSE_MESO, offers=[greedy])
    verdict = svc.check(mandate, session, decision)
    assert "concession_retraction" in verdict.failed_checks


def test_escalation_always_allowed_even_with_broken_mandate():
    _, svc = make_service()
    mandate = make_mandate(agent_identity="mid-forged",
                           status=MandateStatus.CANCELLED)
    decision = Decision(action=DecisionAction.ESCALATE,
                        escalation_reason="anything")
    assert svc.check(mandate, make_session(), decision).ok
