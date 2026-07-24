"""Canonical domain model for the negotiation engine (architecture §5)."""
from __future__ import annotations

import enum
import hashlib
import json
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field

# Semantic aliases — all identifiers are opaque strings.
TenantId = str
SupplierId = str
MandateId = str
SessionId = str
AgentIdentityId = str


# ---------------------------------------------------------------------------
# Suppliers & spend
# ---------------------------------------------------------------------------

class SpendCategory(str, enum.Enum):
    SAAS = "saas"
    LOGISTICS = "logistics"
    FACILITIES = "facilities"
    MARKETING = "marketing"
    MRO = "mro"
    SERVICES = "services"
    OTHER = "other"


class SupplierContact(BaseModel):
    name: str
    email: str
    role: str | None = None
    verified: bool = False  # set by the Supplier Verifier worker


class Supplier(BaseModel):
    id: str
    tenant_id: str
    legal_name: str
    erp_vendor_ids: dict[str, str] = Field(default_factory=dict)
    contacts: list[SupplierContact] = Field(default_factory=list)
    category: SpendCategory = SpendCategory.OTHER
    annual_spend: Decimal = Decimal(0)
    current_payment_terms_days: int = 30
    country: str = ""
    risk_flags: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Negotiable terms & the bounded Contract Space
# ---------------------------------------------------------------------------

class TermType(str, enum.Enum):
    UNIT_PRICE_DISCOUNT_PCT = "unit_price_discount_pct"
    PAYMENT_TERMS_DAYS = "payment_terms_days"
    EARLY_PAY_DISCOUNT_PCT = "early_pay_discount_pct"
    REBATE_TIER_PCT = "rebate_tier_pct"
    REBATE_VOLUME_THRESHOLD = "rebate_volume_threshold"
    CONTRACT_LENGTH_MONTHS = "contract_length_months"
    SLA_CREDIT_PCT = "sla_credit_pct"
    SHIPPING_LIABILITY_LIMIT = "shipping_liability_limit"
    PREFERRED_VENDOR_STATUS = "preferred_vendor_status"


class TermBound(BaseModel):
    """Closed bounds for one negotiable variable.

    ``reservation`` is the walk-away value (BATNA edge, utility 0.0);
    ``target`` is the ideal strategic outcome (utility 1.0). The axis may
    run in either direction (target above or below reservation).
    """
    term: TermType
    reservation: Decimal
    target: Decimal
    step: Decimal
    weight: Decimal  # w_i; all weights in a mandate must sum to 1

    def contains(self, value: Decimal) -> bool:
        lo, hi = sorted((self.reservation, self.target))
        return lo <= value <= hi


class ContractSpace(BaseModel):
    """The complete, pre-approved space of offers the agent may make.

    Nothing outside this space can ever be proposed or accepted — the
    Guardrail Service enforces this as a hard invariant (architecture §14).
    ``joint_constraints`` are boolean expressions over term names, evaluated
    by :mod:`packages.decision.constraints`.
    """
    bounds: list[TermBound]
    joint_constraints: list[str] = Field(default_factory=list)

    def term_bound(self, term: TermType) -> TermBound:
        return next(b for b in self.bounds if b.term == term)

    def term_types(self) -> list[TermType]:
        return [b.term for b in self.bounds]


class Offer(BaseModel):
    """A concrete assignment of every negotiable term — one point x⃗."""
    terms: dict[TermType, Decimal]
    utility: Decimal | None = None       # U(x⃗) as computed by the decision core
    rationale_key: str | None = None

    def stable_hash(self) -> str:
        canon = sorted((t.value, str(v.normalize())) for t, v in self.terms.items())
        return hashlib.sha256(json.dumps(canon).encode()).hexdigest()


# ---------------------------------------------------------------------------
# Mandates: what the agent is authorized to negotiate
# ---------------------------------------------------------------------------

class MandateKind(str, enum.Enum):
    PAYMENT_TERMS = "payment_terms"
    DISCOUNT_RENEWAL = "discount_renewal"
    REBATE = "rebate"
    SPOT_BUY = "spot_buy"
    MNA_ALIGNMENT = "mna_alignment"


class MandateStatus(str, enum.Enum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class Mandate(BaseModel):
    """A signed-off authorization for the engine to negotiate a scope of spend."""
    id: str
    tenant_id: str
    kind: MandateKind
    status: MandateStatus = MandateStatus.DRAFT
    playbook_id: str
    supplier_ids: list[str] = Field(default_factory=list)
    contract_space: ContractSpace
    valid_until: date
    approver: str | None = None          # human who signed off the contract space
    agent_identity: str = ""             # verified machine identity (§14)
    escalation_policy_id: str = "default"
