from decimal import Decimal

from packages.decision.utility import (is_within_space, offer_utility,
                                       term_utility)
from packages.domain.models import Offer, TermType
from tests.helpers import payment_terms_space

D = Decimal
SPACE = payment_terms_space()
DAYS = SPACE.term_bound(TermType.PAYMENT_TERMS_DAYS)
EPD = SPACE.term_bound(TermType.EARLY_PAY_DISCOUNT_PCT)


def test_term_utility_endpoints():
    assert term_utility(DAYS, D(30)) == 0
    assert term_utility(DAYS, D(75)) == 1
    # inverted axis: reservation 2.0 (worst) -> 0, target 0.0 (best) -> 1
    assert term_utility(EPD, D("2.0")) == 0
    assert term_utility(EPD, D("0.0")) == 1


def test_term_utility_clamps_outside_bounds():
    assert term_utility(DAYS, D(15)) == 0
    assert term_utility(DAYS, D(120)) == 1


def test_offer_utility_is_weighted_sum():
    offer = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(75),
                         TermType.EARLY_PAY_DISCOUNT_PCT: D("2.0")})
    assert offer_utility(SPACE, offer) == D("0.6")


def test_within_space_enforces_bounds_and_joint_constraints():
    ideal = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(75),
                         TermType.EARLY_PAY_DISCOUNT_PCT: D("0.0")})
    assert is_within_space(SPACE, ideal)

    below_reservation = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(15),
                                     TermType.EARLY_PAY_DISCOUNT_PCT: D("1.0")})
    assert not is_within_space(SPACE, below_reservation)

    # joint constraint: Net-60+ cannot carry a 2% early-pay discount
    violates_joint = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(60),
                                  TermType.EARLY_PAY_DISCOUNT_PCT: D("2.0")})
    assert not is_within_space(SPACE, violates_joint)

    missing_term = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(60)})
    assert not is_within_space(SPACE, missing_term)
