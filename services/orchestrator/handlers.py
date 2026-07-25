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
from uuid import UUID

from packages.domain.session import (Channel, MessageDirection, NegotiationSession,
                                     SessionState as S, TranscriptMessage)
from packages.events.bus import EventBus
from packages.events.types import (AgreementReached, ContractGenerated,
                                   ErpWritebackConfirmed, HumanReviewRequested,
                                   OpportunityApproved, OutboundMessageReady,
                                   SessionCreated, SessionTerminal,
                                   SignatureCompleted, SignatureDeclined,
                                   SignatureRequested, SupplierMessageReceived,
                                   SupplierVerificationFailed, SupplierVerified,
                                   TurnAudited)
from packages.decision.utility import offer_utility
from services.audit.log import AuditLog
from services.decision.contracts import Decision, DecisionAction
from services.decision.engine import MIN_EXTRACTION_CONFIDENCE, DecisionEngine
from services.guardrail.service import GuardrailService
from services.nlg.service import NlgService
from services.nlu.contracts import ContextVector, SupplierIntent
from services.nlu.service import NluParseError, NluService
from services.orchestrator.machine import transition
from services.orchestrator.repository import ConcurrencyError, Repository
from services.playbook_registry.registry import PlaybookRegistry
from services.telemetry.drift import GovernanceService

DEFAULT_SESSION_LIFETIME = timedelta(days=14)
_MAX_TRACKED_EVENT_IDS = 50  # bound per-session dedup memory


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
        """Create the session and request verification. Outreach does NOT go
        out here — it waits for SupplierVerified so a sanctioned or
        unverified supplier is never contacted (see on_supplier_verified /
        on_supplier_verification_failed below)."""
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
        await self._repo.save(session)
        await self._bus.publish(SessionCreated(
            session_id=session.id, tenant_id=mandate.tenant_id,
            mandate_id=mandate.id, supplier_id=supplier.id))

    async def on_supplier_verified(self, event: SupplierVerified) -> None:
        """Verification cleared: send the opening outreach and open the
        session for supplier replies. This is the only path that sends
        outreach."""
        assert event.session_id is not None
        session = await self._repo.load(event.session_id)
        if session.state != S.CREATED:
            return  # already progressed or aborted; nothing to do
        mandate = await self._repo.load_mandate(session.mandate_id)
        supplier = await self._repo.load_supplier(event.supplier_id)
        playbook = self._playbooks.get(mandate.playbook_id)

        text = self._nlg.render_opening(playbook, supplier)
        now = self._now()
        transition(session, S.OUTREACH_SENT)
        session.transcript.append(TranscriptMessage(
            at=now, direction=MessageDirection.OUTBOUND, raw_text=text))
        transition(session, S.AWAITING_SUPPLIER)
        await self._repo.save(session)
        await self._bus.publish(OutboundMessageReady(
            session_id=session.id, tenant_id=mandate.tenant_id, text=text))

    async def on_supplier_verification_failed(
            self, event: SupplierVerificationFailed) -> None:
        """Sanctioned/unverified supplier: escalate before any outreach is
        ever sent."""
        assert event.session_id is not None
        session = await self._repo.load(event.session_id)
        if session.state != S.CREATED:
            return
        session.escalation_reason = f"supplier_verification_failed: {event.reason}"
        transition(session, S.ESCALATED_HUMAN)
        await self._repo.save(session)
        await self._bus.publish(HumanReviewRequested(
            session_id=session.id, tenant_id=event.tenant_id,
            reason=session.escalation_reason))


class TurnHandler:
    """One negotiation turn: supplier input → bounded outbound response."""

    def __init__(self, repo: Repository, nlu: NluService,
                 decision_engine: DecisionEngine, guardrails: GuardrailService,
                 nlg: NlgService, playbooks: PlaybookRegistry, bus: EventBus,
                 audit: AuditLog, governance: GovernanceService,
                 now_fn: Callable[[], datetime] | None = None) -> None:
        self._repo = repo
        self._nlu = nlu
        self._engine = decision_engine
        self._guardrails = guardrails
        self._nlg = nlg
        self._playbooks = playbooks
        self._bus = bus
        self._audit = audit
        self._governance = governance
        self._now = now_fn or _utcnow

    async def on_supplier_message(self, event: SupplierMessageReceived) -> None:
        await self._handle(event.session_id, event.raw_text,
                           Channel(event.channel), ctx_override=None,
                           event_id=event.event_id)

    async def on_option_selected(self, session_id: str, option_index: int) -> None:
        """Portal one-click acceptance: deterministic, bypasses the NLU.

        No event_id: this arrives directly from an HTTP request, not the
        at-least-once event bus, so bus-redelivery dedup doesn't apply here.
        """
        ctx = ContextVector(
            intent=SupplierIntent.ACCEPT_OPTION,
            accepted_option_index=option_index,
            sentiment=0.5, posture="cooperative",
            model_id="portal", prompt_version="portal-select-v1",
        )
        await self._handle(session_id, f"[portal] selected option {option_index + 1}",
                           Channel.PORTAL_CHAT, ctx_override=ctx, event_id=None)

    # -- turn pipeline ---------------------------------------------------------

    async def _handle(self, session_id: str, raw_text: str, channel: Channel,
                      ctx_override: ContextVector | None,
                      event_id: UUID | None = None) -> None:
        session = await self._repo.load(session_id)
        if session.state != S.AWAITING_SUPPLIER:
            return  # terminal, escalated, or mid-processing: park the message
        if event_id is not None and event_id in session.processed_event_ids:
            return  # redelivery of an event this session already processed

        mandate = await self._repo.load_mandate(session.mandate_id)
        playbook = self._playbooks.get(mandate.playbook_id)

        transition(session, S.PROCESSING_REPLY)
        if event_id is not None:
            session.processed_event_ids.append(event_id)
            if len(session.processed_event_ids) > _MAX_TRACKED_EVENT_IDS:
                session.processed_event_ids = \
                    session.processed_event_ids[-_MAX_TRACKED_EVENT_IDS:]
        session.transcript.append(TranscriptMessage(
            at=self._now(), direction=MessageDirection.INBOUND,
            channel=channel, raw_text=raw_text))
        try:
            # Persist the claim on this turn immediately, not at the end of
            # the pipeline: a concurrent second delivery for the same
            # session (redelivery, duplicate dispatch) will fail here on
            # the optimistic-concurrency check instead of racing all the
            # way to the final save after a wasted NLU call.
            await self._repo.save(session)
        except ConcurrencyError:
            return  # another delivery already claimed this turn; drop this one

        try:
            ctx = ctx_override or await self._nlu.interpret(session, raw_text)
        except NluParseError as exc:
            await self._escalate(session, mandate, str(exc))
            return

        progress = self._progress(session)
        snapshot = session.model_dump(mode="json")   # engine input, for replay
        decision = self._engine.decide(mandate, playbook, session, ctx, progress)

        verdict = await self._guardrails.check(mandate, session, decision)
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

        agreed_utility = None
        if final.action == DecisionAction.ACCEPT and final.offers:
            agreed_utility = float(offer_utility(mandate.contract_space, final.offers[0]))
        self._governance.observe_turn(
            mandate.id,
            escalated=final.action == DecisionAction.ESCALATE,
            guardrail_blocked=not verdict.ok,
            low_confidence=any(t.confidence < MIN_EXTRACTION_CONFIDENCE
                               for t in ctx.extracted_terms),
            sentiment=ctx.sentiment,
            agreed_utility=agreed_utility,
        )
        await self._governance.evaluate_and_enforce(mandate.id)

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
        # An NLU parse failure is itself a low-confidence/escalation signal.
        self._governance.observe_turn(
            mandate.id, escalated=True, guardrail_blocked=False,
            low_confidence=True, sentiment=0.0)
        await self._governance.evaluate_and_enforce(mandate.id)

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
