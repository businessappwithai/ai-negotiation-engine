"""Buyer-side API (architecture §13).

Run locally:  uvicorn services.gateway.app:app --reload
Auth (OIDC), rate limits, and tenant scoping are gateway middleware in
production; omitted in this skeleton.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from packages.domain.models import (ContractSpace, Mandate, MandateKind,
                                    MandateStatus)
from packages.domain.session import SessionState
from packages.events.types import HumanReviewResolved, MandateActivated
from services.app_context import AppContext, build_app_context
from services.orchestrator.machine import transition
from services.orchestrator.repository import NotFound


class CreateMandateRequest(BaseModel):
    id: str
    tenant_id: str
    kind: MandateKind
    playbook_id: str
    supplier_ids: list[str] = []
    contract_space: ContractSpace
    valid_until: date


class ApproveMandateRequest(BaseModel):
    approver: str


class ResolveReviewRequest(BaseModel):
    action: str  # "resume" | "abort"
    resolver: str


def create_app(ctx: AppContext | None = None) -> FastAPI:
    ctx = ctx or build_app_context()
    app = FastAPI(title="AI Negotiation Engine — Buyer API", version="0.1.0")
    app.state.ctx = ctx

    @app.post("/v1/mandates", status_code=201)
    async def create_mandate(body: CreateMandateRequest):
        if any(not (Decimal(0) <= b.weight <= Decimal(1))
               for b in body.contract_space.bounds):
            raise HTTPException(422, "each term weight must be within [0, 1]")
        weights = sum(b.weight for b in body.contract_space.bounds)
        if weights != Decimal(1):
            raise HTTPException(422, f"term weights must sum to 1 (got {weights})")
        try:
            await ctx.repo.load_mandate(body.id)
        except NotFound:
            pass
        else:
            raise HTTPException(409, f"mandate {body.id!r} already exists")
        mandate = Mandate(status=MandateStatus.PENDING_APPROVAL,
                          **body.model_dump())
        await ctx.repo.save_mandate(mandate)
        return mandate

    @app.post("/v1/mandates/{mandate_id}/approve")
    async def approve_mandate(mandate_id: str, body: ApproveMandateRequest):
        mandate = await _mandate(ctx, mandate_id)
        if mandate.status != MandateStatus.PENDING_APPROVAL:
            raise HTTPException(
                409, f"mandate is {mandate.status.value}, not pending approval")
        # Dual control: activation issues a scoped machine identity (§14),
        # scoped to the total annual spend of the mandate's supplier cohort —
        # the ceiling the approver is actually signing off on.
        cohort_spend = Decimal(0)
        for supplier_id in mandate.supplier_ids:
            try:
                supplier = await ctx.repo.load_supplier(supplier_id)
            except NotFound:
                continue
            cohort_spend += supplier.annual_spend
        identity = ctx.identity.issue(
            tenant_id=mandate.tenant_id,
            allowed_mandate_kinds=[mandate.kind],
            max_annual_spend_scope=cohort_spend,
        )
        mandate.status = MandateStatus.ACTIVE
        mandate.approver = body.approver
        mandate.agent_identity = identity.id
        await ctx.repo.save_mandate(mandate)
        await ctx.bus.publish(MandateActivated(
            tenant_id=mandate.tenant_id, mandate_id=mandate.id,
            actor=body.approver))
        return mandate

    @app.post("/v1/mandates/{mandate_id}/pause")
    async def pause_mandate(mandate_id: str):
        mandate = await _mandate(ctx, mandate_id)
        mandate.status = MandateStatus.PAUSED
        await ctx.repo.save_mandate(mandate)
        return mandate

    @app.post("/v1/mandates/{mandate_id}/scan")
    async def scan_mandate(mandate_id: str):
        """Run the opportunity miner over the mandate's supplier cohort."""
        mandate = await _mandate(ctx, mandate_id)
        candidates = await ctx.miner.scan(mandate)
        return {"candidates": [c.model_dump(mode="json") for c in candidates]}

    @app.get("/v1/mandates/{mandate_id}/sessions")
    async def list_sessions(mandate_id: str):
        return await ctx.repo.list_sessions(mandate_id=mandate_id)

    @app.get("/v1/sessions/{session_id}")
    async def get_session(session_id: str):
        return await _session(ctx, session_id)

    @app.get("/v1/sessions/{session_id}/audit")
    async def get_audit(session_id: str):
        await _session(ctx, session_id)  # 404 rather than a hollow "valid" empty chain
        return {
            "chain_valid": ctx.audit.verify_chain(session_id),
            "records": [r.model_dump(mode="json")
                        for r in ctx.audit.records(session_id)],
        }

    @app.get("/v1/reviews")
    async def list_reviews():
        return await ctx.repo.list_sessions(state=SessionState.ESCALATED_HUMAN)

    @app.post("/v1/reviews/{session_id}/resolve")
    async def resolve_review(session_id: str, body: ResolveReviewRequest):
        session = await _session(ctx, session_id)
        if session.state != SessionState.ESCALATED_HUMAN:
            raise HTTPException(409, "session is not escalated")
        if body.action == "resume":
            transition(session, SessionState.AWAITING_SUPPLIER)
        elif body.action == "abort":
            transition(session, SessionState.ABORTED)
        else:
            raise HTTPException(422, "action must be 'resume' or 'abort'")
        session.escalation_reason = None
        await ctx.repo.save(session)
        await ctx.bus.publish(HumanReviewResolved(
            session_id=session.id, action=body.action, actor=body.resolver))
        return session

    return app


async def _mandate(ctx: AppContext, mandate_id: str) -> Mandate:
    try:
        return await ctx.repo.load_mandate(mandate_id)
    except NotFound:
        raise HTTPException(404, "mandate not found") from None


async def _session(ctx: AppContext, session_id: str):
    try:
        return await ctx.repo.load(session_id)
    except NotFound:
        raise HTTPException(404, "session not found") from None


app = create_app()
