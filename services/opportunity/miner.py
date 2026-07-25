"""Opportunity Miner — top of the funnel (architecture §11.3).

v1 scoring is transparent and rule-based (auditable):

    score = spend_weight * annual_spend_norm
          + terms_gap_weight * dpo_gap_norm
          + renewal_proximity_weight * renewal_window_norm
          - risk_penalty(risk_flags)

Candidates above threshold are published as OpportunityCandidateFound;
below-threshold suppliers are reported, never contacted.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from packages.domain.models import Mandate, TermType
from packages.events.bus import EventBus
from packages.events.types import OpportunityCandidateFound
from services.orchestrator.repository import NotFound, Repository


@dataclass
class MinerWeights:
    spend: float = 0.4
    terms_gap: float = 0.4
    renewal_proximity: float = 0.2
    risk_penalty_per_flag: float = 0.25
    threshold: float = 0.2


class OpportunityMiner:
    def __init__(self, repo: Repository, bus: EventBus,
                 weights: MinerWeights | None = None) -> None:
        self._repo = repo
        self._bus = bus
        self._weights = weights or MinerWeights()

    async def scan(self, mandate: Mandate) -> list[OpportunityCandidateFound]:
        suppliers = []
        for supplier_id in mandate.supplier_ids:
            try:
                suppliers.append(await self._repo.load_supplier(supplier_id))
            except NotFound:
                continue  # cohort references a supplier not yet on file; skip it
        if not suppliers:
            return []
        max_spend = max((s.annual_spend for s in suppliers), default=Decimal(0))

        target_dpo: Decimal | None = None
        for bound in mandate.contract_space.bounds:
            if bound.term == TermType.PAYMENT_TERMS_DAYS:
                target_dpo = max(bound.reservation, bound.target)

        candidates = []
        w = self._weights
        for supplier in suppliers:
            spend_norm = float(supplier.annual_spend / max_spend) if max_spend else 0.0
            gap_norm = 0.0
            if target_dpo and target_dpo > 0:
                gap = float(target_dpo) - supplier.current_payment_terms_days
                gap_norm = max(0.0, min(1.0, gap / float(target_dpo)))
            score = (w.spend * spend_norm
                     + w.terms_gap * gap_norm
                     + w.renewal_proximity * 0.0   # renewal data: connector, phase 3
                     - w.risk_penalty_per_flag * len(supplier.risk_flags))
            if score >= w.threshold:
                event = OpportunityCandidateFound(
                    tenant_id=mandate.tenant_id, mandate_id=mandate.id,
                    supplier_id=supplier.id, score=round(score, 4))
                await self._bus.publish(event)
                candidates.append(event)
        return candidates
