"""Multi-objective utility: U(x⃗) = Σ wᵢ·fᵢ(xᵢ)  (architecture §8.1)."""
from __future__ import annotations

from decimal import Decimal

from packages.domain.models import ContractSpace, Offer, TermBound

from . import constraints


def term_utility(bound: TermBound, value: Decimal) -> Decimal:
    """f_i(x_i): linear map, reservation → 0.0, target → 1.0.

    Direction-agnostic: works whether target > reservation (payment days we
    want to raise) or target < reservation (a discount we want to deepen).
    Values outside the bound clamp to [0, 1].
    """
    span = bound.target - bound.reservation
    if span == 0:
        return Decimal(1)
    u = (value - bound.reservation) / span
    return max(Decimal(0), min(Decimal(1), u))


def offer_utility(space: ContractSpace, offer: Offer) -> Decimal:
    """U(x⃗) = Σ w_i · f_i(x_i). Requires a value for every bound term."""
    total = Decimal(0)
    for bound in space.bounds:
        value = offer.terms[bound.term]
        total += bound.weight * term_utility(bound, value)
    return total


def is_within_space(space: ContractSpace, offer: Offer) -> bool:
    """Hard feasibility: every term present and in-bounds, all joint constraints hold."""
    for bound in space.bounds:
        if bound.term not in offer.terms:
            return False
        if not bound.contains(offer.terms[bound.term]):
            return False
    return joint_constraints_hold(space, offer)


def joint_constraints_hold(space: ContractSpace, offer: Offer) -> bool:
    values = {term.value: v for term, v in offer.terms.items()}
    return all(constraints.evaluate(expr, values) for expr in space.joint_constraints)
