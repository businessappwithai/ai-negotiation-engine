"""Shared fixtures: a payment-terms contract space and cohort data."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from packages.domain.models import (ContractSpace, Mandate, MandateKind,
                                    MandateStatus, Supplier, SupplierContact,
                                    TermBound, TermType)

FIXED_NOW = datetime(2026, 7, 24, 12, 0, tzinfo=timezone.utc)

# Comfortably above make_supplier()'s annual_spend so tests that issue an
# identity manually (bypassing the gateway's cohort-spend computation) don't
# trip the guardrail's spend_scope_exceeded check by accident.
SUFFICIENT_SPEND_SCOPE = Decimal(1_000_000)


def fixed_now() -> datetime:
    return FIXED_NOW


def payment_terms_space() -> ContractSpace:
    """Net-30..Net-75 vs a 0..2% early-pay discount trigger.

    Lattice: 4 x 5 = 20 grid points, 18 feasible under the joint constraint
    (Net-60+ may not carry more than a 1.5% early-pay discount).
    """
    return ContractSpace(
        bounds=[
            TermBound(term=TermType.PAYMENT_TERMS_DAYS,
                      reservation=Decimal(30), target=Decimal(75),
                      step=Decimal(15), weight=Decimal("0.6")),
            TermBound(term=TermType.EARLY_PAY_DISCOUNT_PCT,
                      reservation=Decimal("2.0"), target=Decimal("0.0"),
                      step=Decimal("0.5"), weight=Decimal("0.4")),
        ],
        joint_constraints=[
            "not (payment_terms_days >= 60) or early_pay_discount_pct <= 1.5",
        ],
    )


def make_supplier(supplier_id: str = "sup-1") -> Supplier:
    return Supplier(
        id=supplier_id,
        tenant_id="tenant-1",
        legal_name="Acme Supplies",
        contacts=[SupplierContact(name="Jordan Lee",
                                  email="jordan@acme.example",
                                  verified=True)],
        annual_spend=Decimal(250000),
        current_payment_terms_days=30,
    )


def make_mandate(agent_identity: str = "", mandate_id: str = "mand-1",
                 status: MandateStatus = MandateStatus.ACTIVE) -> Mandate:
    return Mandate(
        id=mandate_id,
        tenant_id="tenant-1",
        kind=MandateKind.PAYMENT_TERMS,
        status=status,
        playbook_id="payment_terms_v1",
        supplier_ids=["sup-1"],
        contract_space=payment_terms_space(),
        valid_until=date(2026, 12, 31),
        approver="pat@buyer.example",
        agent_identity=agent_identity,
    )


def counter_ctx_payload(days: int = 30, confidence: float = 0.95) -> dict:
    """A scripted NLU output: supplier counters wanting to keep Net-<days>."""
    return {
        "intent": "counter",
        "extracted_terms": [{
            "term": "payment_terms_days",
            "value": days,
            "confidence": confidence,
            "source_span": f"Net-{days}",
        }],
        "sentiment": 0.1,
        "posture": "neutral",
        "model_id": "fake-llm",
    }


def accept_option_ctx_payload(index: int) -> dict:
    return {
        "intent": "accept_option",
        "accepted_option_index": index,
        "sentiment": 0.6,
        "posture": "cooperative",
        "model_id": "fake-llm",
    }
