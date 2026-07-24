"""The DecisionEngine — sole authority over commercial terms (architecture §8.4).

Deterministic: no I/O, no clock, no randomness. Progress and time are inputs.
Given the same (mandate, playbook, session snapshot, context vector, progress)
it always returns the same Decision — the property audit replay verifies.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal

from packages.decision.concession import ConcessionSchedule
from packages.decision.meso import enumerate_lattice, generate_meso
from packages.decision.utility import is_within_space, offer_utility
from packages.domain.models import Mandate, Offer, TermType
from packages.domain.session import NegotiationSession
from services.nlu.contracts import ContextVector, SupplierIntent
from services.playbook_registry.registry import Playbook

from .contracts import Decision, DecisionAction

MIN_EXTRACTION_CONFIDENCE = 0.7


class DecisionEngine:
    def __init__(self) -> None:
        # Lattices are immutable per contract space; cache by space hash.
        self._lattice_cache: dict[str, list[Offer]] = {}

    def decide(
        self,
        mandate: Mandate,
        playbook: Playbook,
        session: NegotiationSession,
        ctx: ContextVector,
        progress: Decimal,
    ) -> Decision:
        space = mandate.contract_space
        inputs_hash = self._hash(session, ctx, progress)

        # 1. Escalation triggers always win.
        reason = self._escalation_trigger(playbook, space, session, ctx)
        if reason is not None:
            return Decision(action=DecisionAction.ESCALATE,
                            escalation_reason=reason, inputs_hash=inputs_hash)

        # 2. Acceptance is only valid against offers WE actually made — never
        #    against numbers the NLU extracted from supplier text alone.
        if ctx.intent in (SupplierIntent.ACCEPT, SupplierIntent.ACCEPT_OPTION):
            accepted = self._resolve_accepted_offer(session, ctx)
            if accepted is not None and is_within_space(space, accepted):
                return Decision(action=DecisionAction.ACCEPT, offers=[accepted],
                                inputs_hash=inputs_hash)
            return Decision(action=DecisionAction.ESCALATE,
                            escalation_reason="acceptance ambiguous or out of space",
                            inputs_hash=inputs_hash)

        # 3. Hard rejection ends the session politely.
        if ctx.intent == SupplierIntent.REJECT:
            return Decision(action=DecisionAction.WALK_AWAY, inputs_hash=inputs_hash)

        # 4. Stalls and questions re-present the live package without conceding.
        if ctx.intent == SupplierIntent.STALL and session.current_meso:
            return Decision(action=DecisionAction.HOLD,
                            offers=list(session.current_meso), inputs_hash=inputs_hash)
        if ctx.intent == SupplierIntent.CLARIFY and session.current_meso:
            return Decision(action=DecisionAction.CLARIFY,
                            offers=list(session.current_meso), inputs_hash=inputs_hash)

        # 5. Score the supplier's counter against the concession schedule.
        schedule = ConcessionSchedule(
            floor=Decimal(str(playbook.concession.min_acceptable_utility)),
            curve_exponent=Decimal(str(playbook.concession.curve_exponent)),
        )
        demanded = schedule.demanded_utility(progress)

        if ctx.intent == SupplierIntent.COUNTER:
            supplier_offer = self._offer_from_context(space.term_types(), session, ctx)
            if (supplier_offer is not None
                    and is_within_space(space, supplier_offer)
                    and offer_utility(space, supplier_offer) >= demanded):
                return Decision(action=DecisionAction.ACCEPT,
                                offers=[supplier_offer], inputs_hash=inputs_hash)

        # 6. Rounds exhausted → end gracefully.
        if session.round >= session.max_rounds:
            return Decision(action=DecisionAction.WALK_AWAY, inputs_hash=inputs_hash)

        # 7. Otherwise generate the next MESO at the demanded utility level.
        lattice = self._lattice(mandate)
        offers = generate_meso(
            space, lattice, demanded,
            supplier_signal=self._supplier_signal(ctx),
            k=playbook.meso.options_per_round if playbook.meso.enabled else 1,
        )
        if not offers:
            return Decision(action=DecisionAction.ESCALATE,
                            escalation_reason="no feasible offers in contract space",
                            inputs_hash=inputs_hash)
        action = (DecisionAction.PROPOSE_MESO if len(offers) > 1
                  else DecisionAction.COUNTER_SINGLE)
        return Decision(
            action=action,
            offers=offers,
            argumentation_model_id=self._pick_argument(playbook, ctx),
            inputs_hash=inputs_hash,
        )

    # -- helpers --------------------------------------------------------------

    def _lattice(self, mandate: Mandate) -> list[Offer]:
        key = hashlib.sha256(
            mandate.contract_space.model_dump_json().encode()).hexdigest()
        if key not in self._lattice_cache:
            self._lattice_cache[key] = enumerate_lattice(mandate.contract_space)
        return self._lattice_cache[key]

    def _escalation_trigger(self, playbook, space, session, ctx) -> str | None:
        cfg = playbook.escalation
        if ctx.intent == SupplierIntent.REQUEST_HUMAN:
            return "supplier_requests_human"
        if ctx.legal_language_detected and "legal_language_detected" in cfg.flags:
            return "legal_language_detected"
        if (cfg.sentiment_below is not None
                and ctx.sentiment < cfg.sentiment_below):
            return "sentiment_below_threshold"
        if ctx.extracted_terms and any(
                t.confidence < MIN_EXTRACTION_CONFIDENCE for t in ctx.extracted_terms):
            return "low_confidence_extraction"
        if "out_of_bounds_ask" in cfg.flags:
            for extracted in ctx.extracted_terms:
                try:
                    bound = space.term_bound(extracted.term)
                except StopIteration:
                    continue
                if not bound.contains(extracted.value):
                    return "out_of_bounds_ask"
        if (cfg.round_exceeds is not None and session.round >= cfg.round_exceeds):
            return "round_limit_exceeded"
        return None

    @staticmethod
    def _resolve_accepted_offer(session, ctx) -> Offer | None:
        if ctx.accepted_option_index is not None and session.current_meso:
            idx = ctx.accepted_option_index
            if 0 <= idx < len(session.current_meso):
                return session.current_meso[idx]
            return None
        if len(session.current_meso) == 1:
            return session.current_meso[0]
        return None

    @staticmethod
    def _offer_from_context(term_types: list[TermType], session, ctx) -> Offer | None:
        """Merge confidently extracted terms over our last offer to form the
        supplier's implied full position; None if required terms are missing."""
        base: dict[TermType, Decimal] = {}
        if session.current_meso:
            base = dict(session.current_meso[0].terms)
        elif session.offers_made:
            base = dict(session.offers_made[-1].terms)
        for extracted in ctx.extracted_terms:
            if extracted.confidence >= MIN_EXTRACTION_CONFIDENCE:
                base[extracted.term] = extracted.value
        if any(t not in base for t in term_types):
            return None
        return Offer(terms={t: base[t] for t in term_types})

    @staticmethod
    def _supplier_signal(ctx) -> dict[TermType, float]:
        """Which dimensions the supplier has shown they care about."""
        return {t.term: 1.0 for t in ctx.extracted_terms}

    @staticmethod
    def _pick_argument(playbook, ctx) -> str | None:
        models = playbook.argumentation_models
        if not models:
            return None
        if ctx.constraints_mentioned and "market_index_reference" in models:
            return "market_index_reference"
        return models[0]

    @staticmethod
    def _hash(session, ctx, progress: Decimal) -> str:
        payload = {
            "session_id": session.id,
            "round": session.round,
            "state": session.state.value,
            "current_meso": [o.stable_hash() for o in session.current_meso],
            "progress": str(progress),
            "ctx": ctx.model_dump(mode="json"),
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode()).hexdigest()
