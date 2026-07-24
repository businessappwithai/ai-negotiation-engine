"""Canonical, deterministic rendering of term values.

Templates and the number checker share these formatters, so the checker can
assert that every term in a decision appears verbatim in the outbound text.
"""
from __future__ import annotations

from decimal import Decimal

from packages.domain.models import TermType


def num(value: Decimal) -> str:
    v = value.normalize()
    if v == v.to_integral_value():
        return str(int(v))
    return format(v, "f")


def fmt_term(term: TermType, value: Decimal) -> str:
    if term == TermType.UNIT_PRICE_DISCOUNT_PCT:
        return f"a {num(value)}% price discount"
    if term == TermType.PAYMENT_TERMS_DAYS:
        return f"Net-{num(value)} payment terms"
    if term == TermType.EARLY_PAY_DISCOUNT_PCT:
        return f"a {num(value)}% early-payment discount trigger"
    if term == TermType.REBATE_TIER_PCT:
        return f"a {num(value)}% volume rebate"
    if term == TermType.REBATE_VOLUME_THRESHOLD:
        return f"a rebate volume threshold of {num(value)} units"
    if term == TermType.CONTRACT_LENGTH_MONTHS:
        return f"a {num(value)}-month contract term"
    if term == TermType.SLA_CREDIT_PCT:
        return f"a {num(value)}% service-level credit"
    if term == TermType.SHIPPING_LIABILITY_LIMIT:
        return f"a shipping liability limit of {num(value)}"
    if term == TermType.PREFERRED_VENDOR_STATUS:
        return ("preferred vendor status" if value
                else "standard vendor status")
    raise ValueError(f"no formatter for term {term!r}")
