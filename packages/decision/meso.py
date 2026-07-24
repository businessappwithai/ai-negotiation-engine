"""Multiple Equivalent Simultaneous Offers (architecture §8.3).

Given a demanded utility level U*, produce k offers with
U(x⃗₁) ≈ … ≈ U(x⃗ₖ) ≈ U* that trade different terms against each other, so
the supplier self-selects along their own preferences.

Everything here is deterministic: sort keys are total-ordered, so the same
inputs always yield the same MESO (required for audit replay).
"""
from __future__ import annotations

from decimal import Decimal
from itertools import product
from typing import Mapping

from packages.domain.models import ContractSpace, Offer, TermType

from .utility import is_within_space, offer_utility, term_utility

MAX_LATTICE_POINTS = 200_000


class LatticeBudgetExceeded(Exception):
    """The step-grid of this contract space is too large to enumerate.

    Per ADR-0002 the fix is a coarser step or fewer terms — never a silent
    switch to a heuristic, which would break auditability.
    """


def enumerate_lattice(space: ContractSpace) -> list[Offer]:
    """All feasible offers on the step-grid of the contract space, with utility."""
    axes: list[list[tuple[TermType, Decimal]]] = []
    size = 1
    for bound in space.bounds:
        if bound.step <= 0:
            raise ValueError(f"non-positive step for {bound.term}")
        lo, hi = sorted((bound.reservation, bound.target))
        steps: list[Decimal] = []
        v = lo
        while v <= hi:
            steps.append(v)
            v = v + bound.step
        if steps[-1] != hi:
            steps.append(hi)   # always include the boundary point
        size *= len(steps)
        if size > MAX_LATTICE_POINTS:
            raise LatticeBudgetExceeded(
                f"lattice exceeds {MAX_LATTICE_POINTS} points; coarsen steps")
        axes.append([(bound.term, s) for s in steps])

    lattice: list[Offer] = []
    for combo in product(*axes):
        offer = Offer(terms=dict(combo))
        if is_within_space(space, offer):
            offer.utility = offer_utility(space, offer)
            lattice.append(offer)
    return lattice


def generate_meso(
    space: ContractSpace,
    lattice: list[Offer],
    demanded_utility: Decimal,
    supplier_signal: Mapping[TermType, float] | None = None,
    k: int = 3,
    tolerance: Decimal = Decimal("0.02"),
    min_term_diversity: int = 2,
) -> list[Offer]:
    """Pick up to k offers within ±tolerance of U*, maximizing pairwise term
    diversity, tilted toward dimensions the supplier has shown they value."""
    signal = dict(supplier_signal or {})

    band = [o for o in lattice
            if o.utility is not None
            and abs(o.utility - demanded_utility) <= tolerance]
    if len(band) < k:
        band = sorted(
            lattice,
            key=lambda o: (abs((o.utility or Decimal(0)) - demanded_utility), _canon(o)),
        )[: max(k * 4, k)]

    band = _dedupe(band)
    if not band:
        return []
    return _select_diverse(space, band, k, min_term_diversity, signal)


# -- helpers -----------------------------------------------------------------

def _canon(offer: Offer) -> tuple:
    """Total-ordered canonical key for deterministic tie-breaking."""
    return tuple(sorted((t.value, str(v.normalize())) for t, v in offer.terms.items()))


def _dedupe(offers: list[Offer]) -> list[Offer]:
    seen: set[tuple] = set()
    out = []
    for o in offers:
        key = _canon(o)
        if key not in seen:
            seen.add(key)
            out.append(o)
    return out


def _signal_score(space: ContractSpace, offer: Offer,
                  signal: Mapping[TermType, float]) -> float:
    """How generous the offer is, to the supplier, on terms the supplier
    has signalled they care about (lower our per-term utility = more
    supplier-favorable)."""
    score = 0.0
    for term, weight in signal.items():
        try:
            bound = space.term_bound(term)
        except StopIteration:
            continue
        score += weight * float(Decimal(1) - term_utility(bound, offer.terms[term]))
    return score


def _term_diff(a: Offer, b: Offer) -> int:
    return sum(1 for t in a.terms if a.terms[t] != b.terms.get(t))


def _select_diverse(space, band, k, min_term_diversity, signal) -> list[Offer]:
    ordered = sorted(band, key=lambda o: (-_signal_score(space, o, signal), _canon(o)))
    chosen = [ordered[0]]
    remaining = ordered[1:]

    while len(chosen) < k and remaining:
        def rank(o: Offer):
            min_diff = min(_term_diff(o, c) for c in chosen)
            return (min_diff, _signal_score(space, o, signal))

        # Prefer candidates meeting the diversity requirement; relax if none do.
        eligible = [o for o in remaining
                    if min(_term_diff(o, c) for c in chosen) >= min_term_diversity]
        pool = eligible or remaining
        best = max(pool, key=lambda o: (rank(o), tuple(reversed(_canon(o)))))
        chosen.append(best)
        remaining.remove(best)
    return chosen
