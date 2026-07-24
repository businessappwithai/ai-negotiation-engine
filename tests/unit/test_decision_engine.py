from datetime import timedelta
from decimal import Decimal

from packages.domain.models import Offer, TermType
from packages.domain.session import NegotiationSession
from services.decision.contracts import DecisionAction
from services.decision.engine import DecisionEngine
from services.nlu.contracts import ContextVector, SupplierIntent
from services.paths import PLAYBOOKS_DIR
from services.playbook_registry.registry import PlaybookRegistry
from tests.helpers import FIXED_NOW, make_mandate

D = Decimal

PLAYBOOKS = PlaybookRegistry(PLAYBOOKS_DIR)
PLAYBOOK = PLAYBOOKS.get("payment_terms_v1")
MANDATE = make_mandate()


def make_session(**kwargs) -> NegotiationSession:
    defaults = dict(id="sess-x", mandate_id="mand-1", supplier_id="sup-1",
                    created_at=FIXED_NOW, deadline=FIXED_NOW + timedelta(days=14))
    defaults.update(kwargs)
    return NegotiationSession(**defaults)


def decide(session, ctx, progress="0"):
    return DecisionEngine().decide(MANDATE, PLAYBOOK, session, ctx, D(progress))


def test_counter_below_demand_produces_meso():
    ctx = ContextVector(intent=SupplierIntent.COUNTER)
    decision = decide(make_session(), ctx)
    assert decision.action == DecisionAction.PROPOSE_MESO
    assert len(decision.offers) == 3
    assert decision.inputs_hash


def test_determinism_same_inputs_same_decision():
    ctx = ContextVector(intent=SupplierIntent.COUNTER)
    a = decide(make_session(), ctx)
    b = decide(make_session(), ctx)
    assert a.model_dump() == b.model_dump()


def test_accept_option_resolves_against_live_meso_only():
    meso = [
        Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(75),
                     TermType.EARLY_PAY_DISCOUNT_PCT: D("0.5")}),
        Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(60),
                     TermType.EARLY_PAY_DISCOUNT_PCT: D("0.0")}),
    ]
    session = make_session(current_meso=meso)
    ctx = ContextVector(intent=SupplierIntent.ACCEPT_OPTION,
                        accepted_option_index=1)
    decision = decide(session, ctx)
    assert decision.action == DecisionAction.ACCEPT
    assert decision.offers[0].terms == meso[1].terms

    # acceptance with no live offers is ambiguous -> escalate, never invent
    ctx2 = ContextVector(intent=SupplierIntent.ACCEPT)
    decision2 = decide(make_session(), ctx2)
    assert decision2.action == DecisionAction.ESCALATE


def test_supplier_counter_meeting_demand_is_accepted():
    meso = [Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(75),
                         TermType.EARLY_PAY_DISCOUNT_PCT: D("0.0")})]
    session = make_session(current_meso=meso, round=6)
    ctx = ContextVector(
        intent=SupplierIntent.COUNTER,
        extracted_terms=[{"term": "early_pay_discount_pct", "value": "0.5",
                          "confidence": 0.95, "source_span": "0.5%"}])
    # progress 0.5 with e=3 -> demanded ~0.919; Net-75 + 0.5% epd = 0.9 < demanded
    low = decide(session, ctx, progress="0.5")
    assert low.action in (DecisionAction.PROPOSE_MESO, DecisionAction.COUNTER_SINGLE)
    # late in the negotiation the same position clears the schedule
    late = decide(session, ctx, progress="0.95")
    assert late.action == DecisionAction.ACCEPT


def test_request_human_escalates():
    ctx = ContextVector(intent=SupplierIntent.REQUEST_HUMAN)
    decision = decide(make_session(), ctx)
    assert decision.action == DecisionAction.ESCALATE
    assert decision.escalation_reason == "supplier_requests_human"


def test_out_of_bounds_ask_escalates():
    ctx = ContextVector(
        intent=SupplierIntent.COUNTER,
        extracted_terms=[{"term": "early_pay_discount_pct", "value": "5",
                          "confidence": 0.95, "source_span": "5% discount"}])
    decision = decide(make_session(), ctx)
    assert decision.action == DecisionAction.ESCALATE
    assert decision.escalation_reason == "out_of_bounds_ask"


def test_low_confidence_extraction_escalates():
    ctx = ContextVector(
        intent=SupplierIntent.COUNTER,
        extracted_terms=[{"term": "payment_terms_days", "value": "45",
                          "confidence": 0.3, "source_span": "maybe 45?"}])
    decision = decide(make_session(), ctx)
    assert decision.action == DecisionAction.ESCALATE
    assert decision.escalation_reason == "low_confidence_extraction"


def test_reject_walks_away():
    ctx = ContextVector(intent=SupplierIntent.REJECT)
    assert decide(make_session(), ctx).action == DecisionAction.WALK_AWAY


def test_stall_holds_current_package():
    meso = [Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(60),
                         TermType.EARLY_PAY_DISCOUNT_PCT: D("1.0")})]
    session = make_session(current_meso=meso)
    ctx = ContextVector(intent=SupplierIntent.STALL)
    decision = decide(session, ctx)
    assert decision.action == DecisionAction.HOLD
    assert decision.offers[0].terms == meso[0].terms


def test_round_limit_escalates_per_playbook():
    session = make_session(round=12)
    ctx = ContextVector(intent=SupplierIntent.COUNTER)
    decision = decide(session, ctx)
    assert decision.action == DecisionAction.ESCALATE
    assert decision.escalation_reason == "round_limit_exceeded"
