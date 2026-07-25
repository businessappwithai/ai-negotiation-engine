from fastapi.testclient import TestClient

from packages.domain.models import MandateStatus
from packages.domain.session import NegotiationSession, SessionState
from services.app_context import build_app_context
from services.gateway.app import create_app
from tests.helpers import (fixed_now, make_mandate, make_supplier,
                           payment_terms_space)


def make_client():
    ctx = build_app_context(now_fn=fixed_now)
    return TestClient(create_app(ctx)), ctx


def mandate_body(**overrides):
    body = {
        "id": "mand-new",
        "tenant_id": "tenant-1",
        "kind": "payment_terms",
        "playbook_id": "payment_terms_v1",
        "supplier_ids": ["sup-1"],
        "contract_space": payment_terms_space().model_dump(mode="json"),
        "valid_until": "2026-12-31",
    }
    body.update(overrides)
    return body


def test_create_mandate_success():
    client, ctx = make_client()
    resp = client.post("/v1/mandates", json=mandate_body())
    assert resp.status_code == 201
    assert resp.json()["status"] == "pending_approval"


def test_create_mandate_rejects_weights_not_summing_to_one():
    client, ctx = make_client()
    space = payment_terms_space().model_dump(mode="json")
    space["bounds"][0]["weight"] = "0.9"  # total now != 1
    resp = client.post("/v1/mandates", json=mandate_body(contract_space=space))
    assert resp.status_code == 422


def test_approve_unknown_mandate_404():
    client, ctx = make_client()
    resp = client.post("/v1/mandates/does-not-exist/approve", json={"approver": "pat"})
    assert resp.status_code == 404


async def _save_mandate_and_supplier(ctx, mandate=None, supplier=None):
    supplier = supplier or make_supplier()
    mandate = mandate or make_mandate()
    await ctx.repo.save_supplier(supplier)
    await ctx.repo.save_mandate(mandate)
    return mandate, supplier


def test_approve_mandate_activates_and_computes_spend_scope():
    client, ctx = make_client()
    import asyncio
    mandate, supplier = asyncio.run(_save_mandate_and_supplier(
        ctx, mandate=make_mandate(status=MandateStatus.PENDING_APPROVAL)))

    resp = client.post(f"/v1/mandates/{mandate.id}/approve", json={"approver": "pat"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "active"
    assert body["approver"] == "pat"
    identity = ctx.identity._identities[body["agent_identity"]]
    assert identity.max_annual_spend_scope == supplier.annual_spend


def test_pause_mandate():
    client, ctx = make_client()
    import asyncio
    mandate, _ = asyncio.run(_save_mandate_and_supplier(ctx))

    resp = client.post(f"/v1/mandates/{mandate.id}/pause")

    assert resp.status_code == 200
    assert resp.json()["status"] == "paused"


# -- regression: bugs found via a live QA pass (uvicorn, real HTTP, no fixtures
# pre-seeded on the server's behalf) -----------------------------------------


def test_scan_mandate_with_unregistered_supplier_does_not_500():
    # Realistic state via the API alone: there is no supplier-creation
    # endpoint, so a freshly-created mandate's supplier_ids routinely
    # reference suppliers the repo has never seen. This used to crash the
    # whole scan with an unhandled NotFound -> 500.
    client, ctx = make_client()
    resp = client.post("/v1/mandates", json=mandate_body(id="mand-no-supplier"))
    assert resp.status_code == 201

    scan_resp = client.post("/v1/mandates/mand-no-supplier/scan")

    assert scan_resp.status_code == 200
    assert scan_resp.json()["candidates"] == []


def test_create_mandate_rejects_negative_or_over_one_weight():
    client, ctx = make_client()
    space = payment_terms_space().model_dump(mode="json")
    space["bounds"][0]["weight"] = "1.5"
    space["bounds"][1]["weight"] = "-0.5"  # sums to 1.0 but each is out of range

    resp = client.post("/v1/mandates", json=mandate_body(contract_space=space))

    assert resp.status_code == 422


def test_create_mandate_rejects_duplicate_id():
    client, ctx = make_client()
    first = client.post("/v1/mandates", json=mandate_body(id="mand-dup"))
    assert first.status_code == 201

    second = client.post("/v1/mandates", json=mandate_body(id="mand-dup"))

    assert second.status_code == 409
    # the original mandate's state must survive the rejected duplicate
    assert client.get("/v1/mandates/mand-dup/sessions").status_code == 200


def test_approve_mandate_rejects_when_not_pending_approval():
    client, ctx = make_client()
    import asyncio
    mandate, _ = asyncio.run(_save_mandate_and_supplier(
        ctx, mandate=make_mandate(status=MandateStatus.ACTIVE)))

    resp = client.post(f"/v1/mandates/{mandate.id}/approve", json={"approver": "pat"})

    assert resp.status_code == 409


def test_approve_mandate_does_not_reissue_identity_for_paused_mandate():
    client, ctx = make_client()
    import asyncio
    mandate, _ = asyncio.run(_save_mandate_and_supplier(
        ctx, mandate=make_mandate(agent_identity="mid-original",
                                  status=MandateStatus.PAUSED)))

    resp = client.post(f"/v1/mandates/{mandate.id}/approve", json={"approver": "pat"})

    assert resp.status_code == 409
    unchanged = asyncio.run(ctx.repo.load_mandate(mandate.id))
    assert unchanged.agent_identity == "mid-original"
    assert unchanged.status == MandateStatus.PAUSED


def test_get_audit_404_for_unknown_session():
    client, ctx = make_client()
    resp = client.get("/v1/sessions/does-not-exist/audit")
    assert resp.status_code == 404


def test_scan_mandate_returns_candidates():
    client, ctx = make_client()
    import asyncio
    supplier = make_supplier()
    supplier.current_payment_terms_days = 30  # big DPO gap -> qualifies
    mandate, _ = asyncio.run(_save_mandate_and_supplier(ctx, supplier=supplier))

    resp = client.post(f"/v1/mandates/{mandate.id}/scan")

    assert resp.status_code == 200
    assert len(resp.json()["candidates"]) == 1


def test_get_session_404_for_unknown():
    client, ctx = make_client()
    resp = client.get("/v1/sessions/does-not-exist")
    assert resp.status_code == 404


def test_list_reviews_shows_only_escalated_sessions():
    client, ctx = make_client()
    import asyncio

    async def setup():
        mandate, _ = await _save_mandate_and_supplier(ctx)
        from datetime import timedelta
        s1 = NegotiationSession(id="sess-escalated", mandate_id=mandate.id,
                                supplier_id="sup-1", state=SessionState.ESCALATED_HUMAN,
                                created_at=ctx.audit._now(),
                                deadline=ctx.audit._now() + timedelta(days=1))
        s2 = NegotiationSession(id="sess-active", mandate_id=mandate.id,
                                supplier_id="sup-1", state=SessionState.AWAITING_SUPPLIER,
                                created_at=ctx.audit._now(),
                                deadline=ctx.audit._now() + timedelta(days=1))
        await ctx.repo.save(s1)
        await ctx.repo.save(s2)

    asyncio.run(setup())
    resp = client.get("/v1/reviews")
    ids = [s["id"] for s in resp.json()]
    assert ids == ["sess-escalated"]


def test_resolve_review_404_for_unknown_session():
    client, ctx = make_client()
    resp = client.post("/v1/reviews/does-not-exist/resolve",
                       json={"action": "resume", "resolver": "pat"})
    assert resp.status_code == 404


def test_resolve_review_409_when_not_escalated():
    client, ctx = make_client()
    import asyncio

    async def setup():
        mandate, _ = await _save_mandate_and_supplier(ctx)
        from datetime import timedelta
        s = NegotiationSession(id="sess-1", mandate_id=mandate.id, supplier_id="sup-1",
                               state=SessionState.AWAITING_SUPPLIER,
                               created_at=ctx.audit._now(),
                               deadline=ctx.audit._now() + timedelta(days=1))
        await ctx.repo.save(s)

    asyncio.run(setup())
    resp = client.post("/v1/reviews/sess-1/resolve",
                       json={"action": "resume", "resolver": "pat"})
    assert resp.status_code == 409


async def _make_escalated_session(ctx, session_id):
    from datetime import timedelta
    mandate, _ = await _save_mandate_and_supplier(ctx)
    s = NegotiationSession(id=session_id, mandate_id=mandate.id, supplier_id="sup-1",
                           state=SessionState.ESCALATED_HUMAN,
                           escalation_reason="test",
                           created_at=ctx.audit._now(),
                           deadline=ctx.audit._now() + timedelta(days=1))
    await ctx.repo.save(s)


def test_resolve_review_resume():
    client, ctx = make_client()
    import asyncio

    asyncio.run(_make_escalated_session(ctx, "sess-resume"))
    resp = client.post("/v1/reviews/sess-resume/resolve",
                       json={"action": "resume", "resolver": "pat"})
    assert resp.status_code == 200
    assert resp.json()["state"] == "awaiting_supplier"
    assert resp.json()["escalation_reason"] is None


def test_resolve_review_abort():
    client, ctx = make_client()
    import asyncio

    asyncio.run(_make_escalated_session(ctx, "sess-abort"))
    resp = client.post("/v1/reviews/sess-abort/resolve",
                       json={"action": "abort", "resolver": "pat"})
    assert resp.status_code == 200
    assert resp.json()["state"] == "aborted"


def test_resolve_review_invalid_action_422():
    client, ctx = make_client()
    import asyncio

    asyncio.run(_make_escalated_session(ctx, "sess-bogus"))
    resp = client.post("/v1/reviews/sess-bogus/resolve",
                       json={"action": "bogus", "resolver": "pat"})
    assert resp.status_code == 422
