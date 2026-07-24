"""Supplier portal API (architecture §13).

Production adds short-lived signed session tokens (per supplier, per
negotiation) and a WebSocket chat channel; the REST surface below is the
same one those sit on.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from packages.domain.session import SessionState
from packages.events.types import SupplierMessageReceived
from services.app_context import AppContext, build_app_context
from services.nlg.formatting import fmt_term
from services.orchestrator.repository import NotFound


class SupplierMessage(BaseModel):
    text: str


class SelectOption(BaseModel):
    option_index: int  # 1-based, as displayed to the supplier


def create_app(ctx: AppContext | None = None) -> FastAPI:
    ctx = ctx or build_app_context()
    app = FastAPI(title="AI Negotiation Engine — Supplier Portal", version="0.1.0")
    app.state.ctx = ctx

    @app.get("/portal/v1/session/{session_id}")
    async def get_session(session_id: str):
        session = await _session(ctx, session_id)
        return {
            "state": session.state.value,
            "messages": [
                {"at": m.at.isoformat(), "direction": m.direction.value,
                 "text": m.raw_text}
                for m in session.transcript
            ],
            "options": [
                {"index": i + 1,
                 "terms": [fmt_term(t, v) for t, v in sorted(
                     o.terms.items(), key=lambda kv: kv[0].value)]}
                for i, o in enumerate(session.current_meso)
            ],
        }

    @app.post("/portal/v1/session/{session_id}/messages", status_code=202)
    async def post_message(session_id: str, body: SupplierMessage):
        session = await _session(ctx, session_id)
        if session.state != SessionState.AWAITING_SUPPLIER:
            raise HTTPException(409, "session is not awaiting supplier input")
        await ctx.bus.publish(SupplierMessageReceived(
            session_id=session_id, raw_text=body.text))
        return {"status": "accepted"}

    @app.post("/portal/v1/session/{session_id}/select-option", status_code=202)
    async def select_option(session_id: str, body: SelectOption):
        session = await _session(ctx, session_id)
        if not 1 <= body.option_index <= len(session.current_meso):
            raise HTTPException(422, "no such option")
        await ctx.turn_handler.on_option_selected(session_id, body.option_index - 1)
        return {"status": "accepted"}

    return app


async def _session(ctx: AppContext, session_id: str):
    try:
        return await ctx.repo.load(session_id)
    except NotFound:
        raise HTTPException(404, "session not found") from None


app = create_app()
