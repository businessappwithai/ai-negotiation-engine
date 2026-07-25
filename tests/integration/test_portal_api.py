import asyncio
from datetime import timedelta

from fastapi.testclient import TestClient

from packages.domain.models import Offer, TermType
from packages.domain.session import NegotiationSession, SessionState
from services.app_context import build_app_context
from services.portal.app import create_app
from tests.helpers import (SUFFICIENT_SPEND_SCOPE, fixed_now, make_mandate,
                           make_supplier)


def make_client():
    ctx = build_app_context(now_fn=fixed_now)
    return TestClient(create_app(ctx)), ctx


async def save_session(ctx, session_id="sess-1", state=SessionState.AWAITING_SUPPLIER,
                       current_meso=None):
    identity = ctx.identity.issue("tenant-1", [make_mandate().kind],
                                  SUFFICIENT_SPEND_SCOPE)
    mandate = make_mandate(agent_identity=identity.id)
    await ctx.repo.save_mandate(mandate)
    await ctx.repo.save_supplier(make_supplier())
    session = NegotiationSession(
        id=session_id, mandate_id=mandate.id, supplier_id="sup-1", state=state,
        created_at=fixed_now(), deadline=fixed_now() + timedelta(days=1),
        current_meso=current_meso or [],
    )
    await ctx.repo.save(session)
    return session


def test_get_session_404_for_unknown():
    client, ctx = make_client()
    resp = client.get("/portal/v1/session/does-not-exist")
    assert resp.status_code == 404


def test_get_session_returns_state_and_options():
    client, ctx = make_client()
    meso = [Offer(terms={TermType.PAYMENT_TERMS_DAYS: 60,
                         TermType.EARLY_PAY_DISCOUNT_PCT: "1.0"})]
    asyncio.run(save_session(ctx, current_meso=meso))

    resp = client.get("/portal/v1/session/sess-1")

    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "awaiting_supplier"
    assert len(body["options"]) == 1
    assert body["options"][0]["index"] == 1


def test_post_message_accepted_when_awaiting_supplier():
    client, ctx = make_client()
    asyncio.run(save_session(ctx))

    resp = client.post("/portal/v1/session/sess-1/messages", json={"text": "hi"})

    assert resp.status_code == 202


def test_post_message_409_when_not_awaiting_supplier():
    client, ctx = make_client()
    asyncio.run(save_session(ctx, state=SessionState.ESCALATED_HUMAN))

    resp = client.post("/portal/v1/session/sess-1/messages", json={"text": "hi"})

    assert resp.status_code == 409


def test_select_option_out_of_range_422():
    client, ctx = make_client()
    meso = [Offer(terms={TermType.PAYMENT_TERMS_DAYS: 60,
                         TermType.EARLY_PAY_DISCOUNT_PCT: "1.0"})]
    asyncio.run(save_session(ctx, current_meso=meso))

    resp = client.post("/portal/v1/session/sess-1/select-option",
                       json={"option_index": 5})

    assert resp.status_code == 422


def test_select_option_accepted_and_progresses_session():
    client, ctx = make_client()
    meso = [Offer(terms={TermType.PAYMENT_TERMS_DAYS: 60,
                         TermType.EARLY_PAY_DISCOUNT_PCT: "1.0"})]
    asyncio.run(save_session(ctx, current_meso=meso))

    resp = client.post("/portal/v1/session/sess-1/select-option",
                       json={"option_index": 1})

    assert resp.status_code == 202
    session = asyncio.run(ctx.repo.load("sess-1"))
    assert session.agreed_offer is not None
