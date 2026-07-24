"""Concession scheduling (architecture §8.2)."""
from __future__ import annotations

from decimal import Decimal


class ConcessionSchedule:
    """Maps negotiation progress → the utility level the engine demands.

    time_decay (Boulware): hold near target early, concede toward the floor
    as rounds/deadline are consumed::

        demanded_U(t) = floor + (1 - floor) * (1 - t^e)

    where t ∈ [0,1] is progress (round/max_rounds or elapsed/deadline,
    whichever is larger), e = curve_exponent (e > 1 ⇒ tough early), and
    floor = min_acceptable_utility (never accept below this).
    """

    def __init__(self, floor: Decimal, curve_exponent: Decimal) -> None:
        if not Decimal(0) <= floor <= Decimal(1):
            raise ValueError("floor must be within [0, 1]")
        if curve_exponent <= 0:
            raise ValueError("curve_exponent must be positive")
        self.floor = floor
        self.e = curve_exponent

    def demanded_utility(self, progress: Decimal) -> Decimal:
        progress = max(Decimal(0), min(Decimal(1), progress))
        return self.floor + (Decimal(1) - self.floor) * (Decimal(1) - progress ** self.e)
