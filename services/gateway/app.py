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
                                    MandateStatus, SpendCategory, Supplier,
                                    SupplierContact)
from packages.domain.session import SessionState
from packages.events.types import (HumanReviewResolved, MandateActivated,
                                   OpportunityApproved)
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


class CreateSupplierRequest(BaseModel):
    id: str
    tenant_id: str
    legal_name: str
    erp_vendor_ids: dict[str, str] = {}
    contacts: list[SupplierContact] = []
    category: SpendCategory = SpendCategory.OTHER
    annual_spend: Decimal = Decimal(0)
    current_payment_terms_days: int = 30
    country: str = ""
    risk_flags: list[str] = []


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

    @app.post("/v1/suppliers", status_code=201)
    async def create_supplier(body: CreateSupplierRequest):
        """Manual supplier onboarding. Production onboards suppliers via
        the ERP/P2P connectors (architecture §11.1, RequisitionPuller);
        this endpoint is the buyer-console equivalent for suppliers a
        connector hasn't synced yet."""
        try:
            await ctx.repo.load_supplier(body.id)
        except NotFound:
            pass
        else:
            raise HTTPException(409, f"supplier {body.id!r} already exists")
        supplier = Supplier(**body.model_dump())
        await ctx.repo.save_supplier(supplier)
        return supplier

    @app.get("/v1/suppliers/{supplier_id}")
    async def get_supplier(supplier_id: str):
        try:
            return await ctx.repo.load_supplier(supplier_id)
        except NotFound:
            raise HTTPException(404, "supplier not found") from None

    @app.post("/v1/mandates/{mandate_id}/scan")
    async def scan_mandate(mandate_id: str):
        """Run the opportunity miner over the mandate's supplier cohort."""
        mandate = await _mandate(ctx, mandate_id)
        candidates = await ctx.miner.scan(mandate)
        return {"candidates": [c.model_dump(mode="json") for c in candidates]}

    @app.post("/v1/mandates/{mandate_id}/opportunities/{supplier_id}/approve",
              status_code=201)
    async def approve_opportunity(mandate_id: str, supplier_id: str):
        """Turn a scanned candidate into a live negotiation session.

        This is the step /scan alone can't do: /scan only scores and
        reports candidates, it never starts a negotiation. Approving one
        publishes OpportunityApproved, which SessionStarter picks up to
        create the session (and, per the verification gate, only actually
        sends outreach once the supplier clears SupplierVerifier).
        """
        mandate = await _mandate(ctx, mandate_id)
        if mandate.status != MandateStatus.ACTIVE:
            raise HTTPException(409, f"mandate is {mandate.status.value}, not active")
        if supplier_id not in mandate.supplier_ids:
            raise HTTPException(
                422, f"supplier {supplier_id!r} is not in this mandate's cohort")
        try:
            await ctx.repo.load_supplier(supplier_id)
        except NotFound:
            raise HTTPException(404, "supplier not found") from None

        existing = await ctx.repo.list_sessions(mandate_id=mandate_id)
        if any(s.supplier_id == supplier_id and not s.is_terminal for s in existing):
            raise HTTPException(
                409, "a non-terminal session already exists for this "
                     "mandate/supplier pair")

        before_ids = {s.id for s in existing}
        await ctx.bus.publish(OpportunityApproved(
            tenant_id=mandate.tenant_id, mandate_id=mandate_id,
            supplier_id=supplier_id))
        after = await ctx.repo.list_sessions(mandate_id=mandate_id)
        created = [s for s in after
                  if s.id not in before_ids and s.supplier_id == supplier_id]
        if not created:
            # Shouldn't happen: SessionStarter always creates the session
            # before any verification branching, given the guards above.
            raise HTTPException(500, "session was not created")
        return created[0]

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
