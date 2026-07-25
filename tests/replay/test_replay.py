"""Audit replay: every recorded turn re-run through the decision core must
produce byte-identical decisions (architecture §14.2)."""
from decimal import Decimal

import pytest

from packages.events.types import OpportunityApproved, SupplierMessageReceived
from packages.llm.client import FakeLlmClient
from services.app_context import build_app_context
from services.audit.replay import replay_session
from tests.helpers import (SUFFICIENT_SPEND_SCOPE, accept_option_ctx_payload,
                           counter_ctx_payload, fixed_now, make_mandate,
                           make_supplier)


@pytest.fixture
def ctx(tmp_path):
    return build_app_context(llm_client=FakeLlmClient(),
                             now_fn=fixed_now, var_dir=tmp_path)


async def run_negotiation(ctx) -> str:
    identity = ctx.identity.issue("tenant-1", [make_mandate().kind], SUFFICIENT_SPEND_SCOPE)
    mandate = make_mandate(agent_identity=identity.id)
    await ctx.repo.save_mandate(mandate)
    await ctx.repo.save_supplier(make_supplier())
    await ctx.bus.publish(OpportunityApproved(
        tenant_id="tenant-1", mandate_id=mandate.id, supplier_id="sup-1"))
    session = (await ctx.repo.list_sessions(mandate_id=mandate.id))[0]

    fake_llm: FakeLlmClient = ctx.nlu._llm
    fake_llm.enqueue(counter_ctx_payload(days=30))
    await ctx.bus.publish(SupplierMessageReceived(
        session_id=session.id, raw_text="We prefer to keep current terms."))
    fake_llm.enqueue(accept_option_ctx_payload(index=0))
    await ctx.bus.publish(SupplierMessageReceived(
        session_id=session.id, raw_text="Option 1 works."))
    return session.id


async def test_replay_is_divergence_free(ctx):
    session_id = await run_negotiation(ctx)
    report = replay_session(session_id, ctx.audit, ctx.playbooks)
    assert report.turns == 2
    assert report.chain_valid
    assert report.ok, report.divergences


async def test_tampering_is_detected(ctx):
    session_id = await run_negotiation(ctx)
    record = ctx.audit.records(session_id)[0]
    ctx.audit._records[session_id][0].decision = {**record.decision,
                                                  "action": "accept"}
    report = replay_session(session_id, ctx.audit, ctx.playbooks)
    assert not report.ok
