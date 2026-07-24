from decimal import Decimal

import pytest

from packages.decision.concession import ConcessionSchedule

D = Decimal


def test_boulware_shape():
    schedule = ConcessionSchedule(floor=D("0.35"), curve_exponent=D("3.0"))
    assert schedule.demanded_utility(D(0)) == 1
    assert schedule.demanded_utility(D(1)) == D("0.35")
    # e > 1: concedes slowly early -> at halfway, still demands well above midpoint
    halfway = schedule.demanded_utility(D("0.5"))
    assert halfway > D("0.85")


def test_monotonically_non_increasing():
    schedule = ConcessionSchedule(floor=D("0.3"), curve_exponent=D("2.0"))
    values = [schedule.demanded_utility(D(i) / 10) for i in range(11)]
    assert values == sorted(values, reverse=True)


def test_progress_is_clamped():
    schedule = ConcessionSchedule(floor=D("0.3"), curve_exponent=D("2.0"))
    assert schedule.demanded_utility(D("-1")) == 1
    assert schedule.demanded_utility(D("5")) == D("0.3")


def test_rejects_invalid_config():
    with pytest.raises(ValueError):
        ConcessionSchedule(floor=D("1.5"), curve_exponent=D(1))
    with pytest.raises(ValueError):
        ConcessionSchedule(floor=D("0.5"), curve_exponent=D(0))
