"""Orchestrator handlers — the one place the cognitive pipeline is wired
together (architecture §9).

- SessionStarter: OpportunityApproved → session + opening outreach
- TurnHandler:    SupplierMessageReceived → NLU → decision → guardrails →
                  NLG → outbound / agreement / escalation
- LifecycleHandler: contract/signature/ERP events → state transitions
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Callable

from packages.domain.session import (Channel, MessageDirection, NegotiationSession,
                                     SessionState as S, TranscriptMessage)
from packages.events.bus import EventBus
from packages.events.types import (AgreementReached, ContractGenerated,
                                   ErpWritebackConfirmed, HumanReviewRequested,
                                   OpportunityApproved, OutboundMessageReady,
                                   SessionCreated, SessionTerminal,
                                   SignatureCompleted, SignatureDeclined,
                                   SignatureRequested, SupplierMessageReceived,
                                   TurnAudited)
from services.audit.log import AuditLog
from services.decision.contracts import Decision, DecisionAction
from services.decision.engine import DecisionEngine
from services.guardrail.service import GuardrailService
from services.nlg.service import NlgService
from services.nlu.contracts import ContextVector, SupplierIntent
from services.nlu.service import NluParseError, NluService
from services.orchestrator.machine import transition
from services.orchestrator.repository import Repository
from services.playbook_registry.registry import PlaybookRegistry

DEFAULT_SESSION_LIFETIME = timedelta(days=14)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SessionStarter:
    def __init__(self, repo: Repository, playbooks: PlaybookRegistry,
                 nlg: NlgService, bus: EventBus,
                 now_fn: Callable[[], datetime] | None = None) -> None:
        self._repo = repo
        self._playbooks = playbooks
        self._nlg = nlg
        self._bus = bus
        self._now = now_fn or _utcnow

    async def on_opportunity_approved(self, event: OpportunityApproved) -> None:
        mandate = await self._repo.load_mandate(event.mandate_id)
        if mandate.status.value != "active":
            return
        supplier = await self._repo.load_supplier(event.supplier_id)
        playbook = self._playbooks.get(mandate.playbook_id)

        now = self._now()
        session = NegotiationSession(
            id=f"sess-{uuid.uuid4().hex[:12]}",
            mandate_id=mandate.id,
            supplier_id=supplier.id,
            created_at=now,
            deadline=now + DEFAULT_SESSION_LIFETIME,
            max_rounds=playbook.escalation.round_exceeds or 12,
        )
        text = self._nlg.render_opening(playbook, supplier)
        transition(session, S.OUTREACH_SENT)
        session.transcript.append(TranscriptMessage(
            at=now, direction=MessageDirection.OUTBOUND, raw_text=text))
        transition(session, S.AWAITING_SUPPLIER)
        await self._repo.save(session)

        await self._bus.publish(SessionCreated(
            session_id=session.id, tenant_id=mandate.tenant_id,
            mandate_id=mandate.id, supplier_id=supplier.id))
        await self._bus.publish(OutboundMessageReady(
            session_id=session.id, tenant_id=mandate.tenant_id, text=text))


class TurnHandler:
    """One negotiation turn: supplier input → bounded outbound response."""

    def __init__(self, repo: Repository, nlu: NluService,
                 decision_engine: DecisionEngine, guardrails: GuardrailService,
                 nlg: NlgService, playbooks: PlaybookRegistry, bus: EventBus,
                 audit: AuditLog,
                 now_fn: Callable[[], datetime] | None = None) -> None:
        self._repo = repo
        self._nlu = nlu
        self._engine = decision_engine
        self._guardrails = guardrails
        self._nlg = nlg
        self._playbooks = playbooks
        self._bus = bus
        self._audit = audit
        self._now = now_fn or _utcnow

    async def on_supplier_message(self, event: SupplierMessageReceived) -> None:
        await self._handle(event.session_id, event.raw_text,
                           Channel(event.channel), ctx_override=None)

    async def on_option_selected(self, session_id: str, option_index: int) -> None:
        """Portal one-click acceptance: deterministic, bypasses the NLU."""
        ctx = ContextVector(
            intent=SupplierIntent.ACCEPT_OPTION,
            accepted_option_index=option_index,
            sentiment=0.5, posture="cooperative",
            model_id="portal", prompt_version="portal-select-v1",
        )
        await self._handle(session_id, f"[portal] selected option {option_index + 1}",
                           Channel.PORTAL_CHAT, ctx_override=ctx)

    # -- turn pipeline ---------------------------------------------------------

    async def _handle(self, session_id: str, raw_text: str, channel: Channel,
                      ctx_override: ContextVector | None) -> None:
        session = await self._repo.load(session_id)
        if session.state != S.AWAITING_SUPPLIER:
            return  # terminal, escalated, or mid-processing: park the message

        mandate = await self._repo.load_mandate(session.mandate_id)
        playbook = self._playbooks.get(mandate.playbook_id)

        transition(session, S.PROCESSING_REPLY)
        session.transcript.append(TranscriptMessage(
            at=self._now(), direction=MessageDirection.INBOUND,
            channel=channel, raw_text=raw_text))

        try:
            ctx = ctx_override or await self._nlu.interpret(session, raw_text)
        except NluParseError as exc:
            await self._escalate(session, mandate, str(exc))
            return

        progress = self._progress(session)
        snapshot = session.model_dump(mode="json")   # engine input, for replay
        decision = self._engine.decide(mandate, playbook, session, ctx, progress)

        verdict = self._guardrails.check(mandate, session, decision)
        final = decision if verdict.ok else decision.to_escalation(verdict.reason or "blocked")

        record = await self._audit.record_turn(
            session_id=session.id,
            mandate=mandate.model_dump(mode="json"),
            session_snapshot=snapshot,
            context_vector=ctx.model_dump(mode="json"),
            progress=str(progress),
            decision=decision.model_dump(mode="json"),
            final_action=final.action.value,
            verdict={"ok": verdict.ok, "reason": verdict.reason,
                     "failed_checks": verdict.failed_checks},
        )
        await self._bus.publish(TurnAudited(
            session_id=session.id, tenant_id=mandate.tenant_id,
            record_hash=record.record_hash, seq=record.seq))

        await self._apply(session, mandate, playbook, final)

    async def _apply(self, session, mandate, playbook, decision: Decision) -> None:
        # NOTE: each branch persists the session BEFORE publishing events —
        # downstream handlers (contract, signature, ERP write-back) reload the
        # session and continue the state machine from the stored version.
        if decision.action == DecisionAction.ACCEPT:
            session.agreed_offer = decision.offers[0]
            transition(session, S.AGREEMENT_REACHED)
            await self._repo.save(session)
            supplier = await self._repo.load_supplier(session.supplier_id)
            await self._bus.publish(AgreementReached(
                session_id=session.id, tenant_id=mandate.tenant_id,
                mandate_id=mandate.id, supplier_id=session.supplier_id,
                agreed_offer=decision.offers[0],
                offer_hash=decision.offers[0].stable_hash(),
                contract_template=playbook.contract_template,
                supplier_snapshot=supplier.model_dump(mode="json"),
                effective_date=self._now().date(),
            ))
        elif decision.action in (DecisionAction.PROPOSE_MESO,
                                 DecisionAction.COUNTER_SINGLE,
                                 DecisionAction.HOLD,
                                 DecisionAction.CLARIFY):
            text = await self._nlg.render(decision)
            if decision.action in (DecisionAction.PROPOSE_MESO,
                                   DecisionAction.COUNTER_SINGLE):
                session.current_meso = list(decision.offers)
                session.offers_made.extend(decision.offers)
                session.round += 1
            session.transcript.append(TranscriptMessage(
                at=self._now(), direction=MessageDirection.OUTBOUND,
                raw_text=text,
                offer_ids=[o.stable_hash() for o in decision.offers]))
            transition(session, S.COUNTER_PROPOSED)
            transition(session, S.AWAITING_SUPPLIER)
            await self._repo.save(session)
            await self._bus.publish(OutboundMessageReady(
                session_id=session.id, tenant_id=mandate.tenant_id,
                text=text, offers=list(decision.offers)))
        elif decision.action == DecisionAction.ESCALATE:
            session.escalation_reason = decision.escalation_reason
            transition(session, S.ESCALATED_HUMAN)
            await self._repo.save(session)
            await self._bus.publish(HumanReviewRequested(
                session_id=session.id, tenant_id=mandate.tenant_id,
                reason=decision.escalation_reason or "unspecified"))
        elif decision.action == DecisionAction.WALK_AWAY:
            text = await self._nlg.render(decision)
            session.transcript.append(TranscriptMessage(
                at=self._now(), direction=MessageDirection.OUTBOUND, raw_text=text))
            transition(session, S.DECLINED)
            await self._repo.save(session)
            await self._bus.publish(OutboundMessageReady(
                session_id=session.id, tenant_id=mandate.tenant_id, text=text))
            await self._bus.publish(SessionTerminal(
                session_id=session.id, tenant_id=mandate.tenant_id,
                final_state=S.DECLINED.value))

    async def _escalate(self, session, mandate, reason: str) -> None:
        session.escalation_reason = reason
        transition(session, S.ESCALATED_HUMAN)
        await self._repo.save(session)
        await self._bus.publish(HumanReviewRequested(
            session_id=session.id, tenant_id=mandate.tenant_id, reason=reason))

    def _progress(self, session: NegotiationSession) -> Decimal:
        by_rounds = Decimal(session.round) / Decimal(session.max_rounds)
        total = (session.deadline - session.created_at).total_seconds()
        elapsed = (self._now() - session.created_at).total_seconds()
        by_time = Decimal(0)
        if total > 0:
            by_time = (Decimal(str(elapsed)) / Decimal(str(total))).quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_EVEN)
        return min(Decimal(1), max(by_rounds, by_time, Decimal(0)))


class LifecycleHandler:
    """Applies automation-layer outcomes to the session state machine.

    Must be subscribed to the bus BEFORE the automation workers so each
    transition lands before the next stage fires (mirrors partition ordering
    in production).
    """

    def __init__(self, repo: Repository, bus: EventBus) -> None:
        self._repo = repo
        self._bus = bus

    async def on_contract_generated(self, event: ContractGenerated) -> None:
        await self._transition(event.session_id, S.CONTRACT_GENERATED)

    async def on_signature_requested(self, event: SignatureRequested) -> None:
        await self._transition(event.session_id, S.SENT_FOR_SIGNATURE)

    async def on_signature_completed(self, event: SignatureCompleted) -> None:
        await self._transition(event.session_id, S.SIGNED)

    async def on_signature_declined(self, event: SignatureDeclined) -> None:
        session = await self._repo.load(event.session_id)
        session.escalation_reason = f"signature_declined: {event.reason}"
        transition(session, S.ESCALATED_HUMAN)
        await self._repo.save(session)
        await self._bus.publish(HumanReviewRequested(
            session_id=session.id, reason=session.escalation_reason))

    async def on_erp_writeback_confirmed(self, event: ErpWritebackConfirmed) -> None:
        session = await self._transition(event.session_id, S.WRITTEN_BACK)
        await self._bus.publish(SessionTerminal(
            session_id=session.id, final_state=S.WRITTEN_BACK.value))

    async def _transition(self, session_id: str, to: S) -> NegotiationSession:
        session = await self._repo.load(session_id)
        transition(session, to)
        await self._repo.save(session)
        return session
