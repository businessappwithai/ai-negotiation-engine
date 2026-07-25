"""Guardrail Service — the final hard gate before any outbound commercial
communication (architecture §8.5, §14).

Feasibility checking here is deliberately an independent implementation from
``packages.decision.utility`` (only the joint-constraint expression evaluator
is shared), so a single bug cannot both produce and approve an out-of-bounds
offer.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Callable

from packages.decision import constraints
from packages.domain.models import ContractSpace, Mandate, MandateStatus, Offer
from packages.domain.session import NegotiationSession
from packages.identity.machine import IdentityError, InMemoryIdentityService, MachineIdentity
from services.decision.contracts import Decision, DecisionAction
from services.orchestrator.repository import NotFound, Repository

# Actions that carry commercial commitments and therefore face every check.
_OFFER_BEARING = {
    DecisionAction.ACCEPT,
    DecisionAction.PROPOSE_MESO,
    DecisionAction.COUNTER_SINGLE,
    DecisionAction.HOLD,
    DecisionAction.CLARIFY,
}

_CONCESSION_EPS = Decimal("0.000001")


@dataclass
class GuardrailVerdict:
    ok: bool
    reason: str | None = None
    failed_checks: list[str] = field(default_factory=list)


class GuardrailService:
    def __init__(
        self,
        identity_service: InMemoryIdentityService,
        repo: Repository,
        today_fn: Callable[[], date] | None = None,
    ) -> None:
        self._identity = identity_service
        self._repo = repo
        self._today = today_fn or date.today

    async def check(self, mandate: Mandate, session: NegotiationSession,
                    decision: Decision) -> GuardrailVerdict:
        # Escalations and walk-aways carry no commercial commitment; they are
        # always allowed so a broken mandate can still fail safe.
        if decision.action not in _OFFER_BEARING:
            return GuardrailVerdict(ok=True)

        failed: list[str] = []
        if mandate.status != MandateStatus.ACTIVE:
            failed.append("mandate_not_active")
        if mandate.valid_until < self._today():
            failed.append("mandate_expired")
        if session.is_terminal:
            failed.append("session_terminal")
        if session.round > session.max_rounds:
            failed.append("round_limit_exceeded")

        for offer in decision.offers:
            if not self._offer_in_space(mandate.contract_space, offer):
                failed.append("offer_out_of_space")
                break

        if decision.action in (DecisionAction.PROPOSE_MESO, DecisionAction.COUNTER_SINGLE):
            if not self._concessions_monotonic(mandate.contract_space, session, decision):
                failed.append("concession_retraction")

        identity: MachineIdentity | None = None
        try:
            identity = self._identity.verify(mandate.agent_identity, mandate.kind)
        except IdentityError:
            failed.append("invalid_machine_identity")

        if identity is not None and not await self._cohort_spend_within_scope(mandate, identity):
            failed.append("spend_scope_exceeded")

        if failed:
            return GuardrailVerdict(
                ok=False,
                reason="guardrail_blocked: " + ",".join(failed),
                failed_checks=failed,
            )
        return GuardrailVerdict(ok=True)

    async def _cohort_spend_within_scope(self, mandate: Mandate,
                                         identity: MachineIdentity) -> bool:
        """The identity's max_annual_spend_scope is a ceiling on the total
        annual spend of the supplier cohort it was authorized to touch
        (architecture §14.1). Offer terms are percentages/days, not dollar
        amounts, so this checks cohort membership against the ceiling set at
        approval time — not a running total of negotiated dollar value."""
        if not mandate.supplier_ids:
            return True
        total = Decimal(0)
        for supplier_id in mandate.supplier_ids:
            try:
                supplier = await self._repo.load_supplier(supplier_id)
            except NotFound:
                continue
            total += supplier.annual_spend
        return total <= identity.max_annual_spend_scope

    # -- independent feasibility implementation --------------------------------

    @staticmethod
    def _offer_in_space(space: ContractSpace, offer: Offer) -> bool:
        for bound in space.bounds:
            value = offer.terms.get(bound.term)
            if value is None:
                return False
            lo = min(bound.reservation, bound.target)
            hi = max(bound.reservation, bound.target)
            if value < lo or value > hi:
                return False
        values = {t.value: v for t, v in offer.terms.items()}
        try:
            return all(constraints.evaluate(expr, values)
                       for expr in space.joint_constraints)
        except constraints.ConstraintError:
            return False

    @classmethod
    def _concessions_monotonic(cls, space: ContractSpace,
                               session: NegotiationSession,
                               decision: Decision) -> bool:
        """Never retract value already given: a new package must not demand
        more utility (for us) than the most generous offer already on the
        table."""
        if not session.offers_made:
            return True
        prior_floor = min(cls._utility(space, o) for o in session.offers_made)
        new_floor = min(cls._utility(space, o) for o in decision.offers)
        return new_floor <= prior_floor + _CONCESSION_EPS

    @staticmethod
    def _utility(space: ContractSpace, offer: Offer) -> Decimal:
        total = Decimal(0)
        for bound in space.bounds:
            span = bound.target - bound.reservation
            if span == 0:
                u = Decimal(1)
            else:
                u = (offer.terms[bound.term] - bound.reservation) / span
                u = max(Decimal(0), min(Decimal(1), u))
            total += bound.weight * u
        return total
