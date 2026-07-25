"""End-to-end simulated negotiation over the full wired graph:

opportunity → outreach → supplier counter → MESO → option acceptance →
agreement → contract → e-signature → ERP write-back → WRITTEN_BACK,
with a verifiable audit chain at the end.

The LLM is scripted (FakeLlmClient), everything else is the real code path.
"""
from decimal import Decimal

import pytest

from packages.domain.models import TermType
from packages.domain.session import SessionState
from packages.events.types import (AgreementReached, HumanReviewRequested,
                                   OpportunityApproved, OutboundMessageReady,
                                   SessionTerminal, SupplierMessageReceived,
                                   SupplierVerified)
from packages.llm.client import FakeLlmClient
from services.app_context import build_app_context
from tests.helpers import (SUFFICIENT_SPEND_SCOPE, accept_option_ctx_payload,
                           counter_ctx_payload, fixed_now, make_mandate,
                           make_supplier)


@pytest.fixture
def ctx(tmp_path):
    return build_app_context(llm_client=FakeLlmClient(),
                             now_fn=fixed_now, var_dir=tmp_path)


async def start_session(ctx):
    identity = ctx.identity.issue("tenant-1",
                                  [make_mandate().kind], SUFFICIENT_SPEND_SCOPE)
    mandate = make_mandate(agent_identity=identity.id)
    await ctx.repo.save_mandate(mandate)
    await ctx.repo.save_supplier(make_supplier())
    await ctx.bus.publish(OpportunityApproved(
        tenant_id="tenant-1", mandate_id=mandate.id, supplier_id="sup-1"))
    sessions = await ctx.repo.list_sessions(mandate_id=mandate.id)
    assert len(sessions) == 1
    return mandate, sessions[0]


async def test_full_negotiation_to_written_back(ctx):
    fake_llm: FakeLlmClient = ctx.nlu._llm

    mandate, session = await start_session(ctx)
    assert session.state == SessionState.AWAITING_SUPPLIER
    assert any(isinstance(e, SupplierVerified) for e in ctx.bus.published)

    # Round 1: supplier pushes back; engine responds with a 3-option MESO.
    fake_llm.enqueue(counter_ctx_payload(days=30))
    await ctx.bus.publish(SupplierMessageReceived(
        session_id=session.id, raw_text="We would prefer to keep our current terms."))
    session = await ctx.repo.load(session.id)
    assert session.state == SessionState.AWAITING_SUPPLIER
    assert session.round == 1
    assert len(session.current_meso) == 3

    outbound = [e for e in ctx.bus.published if isinstance(e, OutboundMessageReady)]
    meso_message = outbound[-1]
    assert "Option 1" in meso_message.text and "Option 3" in meso_message.text

    # Round 2: supplier picks option 2 -> agreement -> automation cascade.
    fake_llm.enqueue(accept_option_ctx_payload(index=1))
    await ctx.bus.publish(SupplierMessageReceived(
        session_id=session.id, raw_text="Option 2 works for us."))

    final = await ctx.repo.load(session.id)
    assert final.state == SessionState.WRITTEN_BACK
    assert final.agreed_offer is not None
    assert final.agreed_offer.terms == session.current_meso[1].terms

    # Automation side effects: contract stored, envelope created, ERP updated.
    agreement = next(e for e in ctx.bus.published if isinstance(e, AgreementReached))
    assert ctx.doc_store.find(session.id, agreement.offer_hash) is not None
    assert len(ctx.esign.envelopes) == 1
    agreed_days = int(final.agreed_offer.terms[TermType.PAYMENT_TERMS_DAYS])
    assert ctx.connector.payment_term_updates[0]["new_terms_days"] == agreed_days
    assert any(isinstance(e, SessionTerminal) for e in ctx.bus.published)

    # Audit: two turns, chain intact.
    assert len(ctx.audit.records(session.id)) == 2
    assert ctx.audit.verify_chain(session.id)


async def test_supplier_requesting_human_escalates(ctx):
    fake_llm: FakeLlmClient = ctx.nlu._llm
    _, session = await start_session(ctx)

    fake_llm.enqueue({"intent": "request_human", "model_id": "fake-llm"})
    await ctx.bus.publish(SupplierMessageReceived(
        session_id=session.id, raw_text="I want to talk to a real person."))

    escalated = await ctx.repo.load(session.id)
    assert escalated.state == SessionState.ESCALATED_HUMAN
    assert escalated.escalation_reason == "supplier_requests_human"
    assert any(isinstance(e, HumanReviewRequested) for e in ctx.bus.published)


async def test_paused_mandate_blocks_offers(ctx):
    fake_llm: FakeLlmClient = ctx.nlu._llm
    mandate, session = await start_session(ctx)

    mandate.status = mandate.status.PAUSED
    await ctx.repo.save_mandate(mandate)

    fake_llm.enqueue(counter_ctx_payload(days=45))
    await ctx.bus.publish(SupplierMessageReceived(
        session_id=session.id, raw_text="Could we do Net-45?"))

    blocked = await ctx.repo.load(session.id)
    assert blocked.state == SessionState.ESCALATED_HUMAN
    assert "guardrail_blocked" in (blocked.escalation_reason or "")
