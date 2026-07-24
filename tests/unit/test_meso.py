from decimal import Decimal

import pytest

from packages.decision.meso import (LatticeBudgetExceeded, enumerate_lattice,
                                    generate_meso)
from packages.decision.utility import is_within_space
from packages.domain.models import ContractSpace, TermBound, TermType
from tests.helpers import payment_terms_space

D = Decimal
SPACE = payment_terms_space()


def test_lattice_enumerates_feasible_grid():
    lattice = enumerate_lattice(SPACE)
    # 4 x 5 grid minus the two points violating the joint constraint
    assert len(lattice) == 18
    assert all(is_within_space(SPACE, o) for o in lattice)
    assert all(o.utility is not None for o in lattice)


def test_lattice_budget_guard():
    huge = ContractSpace(bounds=[
        TermBound(term=TermType.PAYMENT_TERMS_DAYS, reservation=D(0),
                  target=D(1000), step=D("0.001"), weight=D(1)),
    ])
    with pytest.raises(LatticeBudgetExceeded):
        enumerate_lattice(huge)


def test_meso_is_deterministic_and_diverse():
    lattice = enumerate_lattice(SPACE)
    first = generate_meso(SPACE, lattice, D("0.6"))
    second = generate_meso(SPACE, lattice, D("0.6"))
    assert [o.terms for o in first] == [o.terms for o in second]
    assert len(first) == 3
    # options are distinct packages
    hashes = {o.stable_hash() for o in first}
    assert len(hashes) == 3


def test_meso_band_respects_tolerance_when_band_is_rich():
    lattice = enumerate_lattice(SPACE)
    offers = generate_meso(SPACE, lattice, D("0.6"), tolerance=D("0.1"), k=3)
    for offer in offers:
        assert abs(offer.utility - D("0.6")) <= D("0.1")


def test_supplier_signal_tilts_selection():
    lattice = enumerate_lattice(SPACE)
    neutral = generate_meso(SPACE, lattice, D("0.6"))
    tilted = generate_meso(SPACE, lattice, D("0.6"),
                           supplier_signal={TermType.PAYMENT_TERMS_DAYS: 1.0})
    # the seed option should be at least as supplier-favorable on payment days
    assert (tilted[0].terms[TermType.PAYMENT_TERMS_DAYS]
            <= neutral[0].terms[TermType.PAYMENT_TERMS_DAYS])
