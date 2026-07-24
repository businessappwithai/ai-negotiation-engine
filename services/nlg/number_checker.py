"""Deterministic verifier: no hallucinated figure can ever reach a supplier.

Every numeral in the rendered text must belong to the decision's offers (or
the explicitly allowed extras, e.g. option indices), and every offer term
must appear in its canonical formatted form. Any mismatch fails closed
(architecture §7.2).
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Iterable

from packages.domain.models import Offer

from .formatting import fmt_term

_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")


class NumberCheckError(RuntimeError):
    pass


def assert_terms_match(
    text: str,
    offers: list[Offer],
    extra_allowed: Iterable[str] = (),
) -> None:
    allowed: set[Decimal] = {Decimal(x) for x in extra_allowed}
    allowed |= {Decimal(i) for i in range(1, len(offers) + 1)}  # option indices
    for offer in offers:
        allowed |= set(offer.terms.values())

    for token in _NUMBER_RE.findall(text):
        if Decimal(token) not in allowed:
            raise NumberCheckError(
                f"unauthorized number {token!r} in outbound text")

    for offer in offers:
        for term, value in offer.terms.items():
            rendered = fmt_term(term, value)
            if rendered not in text:
                raise NumberCheckError(
                    f"offer term missing from outbound text: {rendered!r}")
