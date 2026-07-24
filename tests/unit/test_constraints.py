from decimal import Decimal

import pytest

from packages.decision.constraints import ConstraintError, evaluate

VALUES = {"payment_terms_days": Decimal(60),
          "early_pay_discount_pct": Decimal("1.5")}


def test_implication_pattern():
    expr = "not (payment_terms_days >= 60) or early_pay_discount_pct <= 1.5"
    assert evaluate(expr, VALUES)
    assert not evaluate(expr, {**VALUES, "early_pay_discount_pct": Decimal("2.0")})


def test_chained_comparison_and_boolean_ops():
    assert evaluate("30 <= payment_terms_days <= 75", VALUES)
    assert evaluate("payment_terms_days > 30 and early_pay_discount_pct < 2", VALUES)


def test_unknown_term_raises():
    with pytest.raises(ConstraintError):
        evaluate("unknown_term > 1", VALUES)


def test_unsafe_constructs_rejected():
    with pytest.raises(ConstraintError):
        evaluate("__import__('os').system('true')", VALUES)
    with pytest.raises(ConstraintError):
        evaluate("payment_terms_days + 1 > 2", VALUES)  # arithmetic not allowed
