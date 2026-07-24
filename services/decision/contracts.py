"""Decision contract (architecture §8.4)."""
from __future__ import annotations

import enum

from pydantic import BaseModel, Field

from packages.domain.models import Offer


class DecisionAction(str, enum.Enum):
    ACCEPT = "accept"                  # supplier's position clears demanded utility
    PROPOSE_MESO = "propose_meso"      # present k equivalent options
    COUNTER_SINGLE = "counter_single"  # single counter (MESO disabled/exhausted)
    HOLD = "hold"                      # restate current offer (supplier stalling)
    CLARIFY = "clarify"                # answer question, no new offer
    ESCALATE = "escalate"              # route to human review queue
    WALK_AWAY = "walk_away"            # politely end (below floor / rounds exhausted)


class Decision(BaseModel):
    action: DecisionAction
    offers: list[Offer] = Field(default_factory=list)  # 1 for counter/accept, k for MESO
    escalation_reason: str | None = None
    argumentation_model_id: str | None = None
    inputs_hash: str = ""    # sha256 of (session snapshot, context vector) → replayability

    def to_escalation(self, reason: str) -> "Decision":
        return Decision(
            action=DecisionAction.ESCALATE,
            offers=[],
            escalation_reason=reason,
            inputs_hash=self.inputs_hash,
        )
