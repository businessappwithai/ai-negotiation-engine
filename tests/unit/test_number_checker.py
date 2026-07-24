from decimal import Decimal

import pytest

from packages.domain.models import Offer, TermType
from services.nlg.number_checker import NumberCheckError, assert_terms_match

D = Decimal

OFFER = Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(60),
                     TermType.EARLY_PAY_DISCOUNT_PCT: D("1.5")})


def test_accepts_text_with_exact_terms():
    text = ("Option 1: a 1.5% early-payment discount trigger, "
            "Net-60 payment terms.")
    assert_terms_match(text, [OFFER])


def test_rejects_hallucinated_number():
    text = ("Option 1: a 1.5% early-payment discount trigger, "
            "Net-60 payment terms, plus a 7% bonus.")
    with pytest.raises(NumberCheckError):
        assert_terms_match(text, [OFFER])


def test_rejects_missing_term():
    text = "Option 1: Net-60 payment terms."
    with pytest.raises(NumberCheckError):
        assert_terms_match(text, [OFFER])


def test_option_indices_are_allowed():
    offers = [OFFER,
              Offer(terms={TermType.PAYMENT_TERMS_DAYS: D(60),
                           TermType.EARLY_PAY_DISCOUNT_PCT: D("1.5")})]
    text = ("Option 1: a 1.5% early-payment discount trigger, Net-60 payment terms.\n"
            "Option 2: a 1.5% early-payment discount trigger, Net-60 payment terms.")
    assert_terms_match(text, offers)
