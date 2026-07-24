"""Event catalog (architecture §12).

Events are the system of record — the audit log and all projections derive
from them. Delivery is at-least-once, so every consumer must be idempotent
(dedupe on ``event_id``).
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from packages.domain.models import Offer


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class BaseEvent(BaseModel):
    event_id: UUID = Field(default_factory=uuid4)
    occurred_at: datetime = Field(default_factory=_utcnow)
    tenant_id: str = ""
    session_id: str | None = None
    actor: str = "system"            # machine identity or human user id
    causation_id: UUID | None = None

    @property
    def event_type(self) -> str:
        return type(self).__name__


# -- opportunity.v1 ----------------------------------------------------------

class OpportunityCandidateFound(BaseEvent):
    mandate_id: str
    supplier_id: str
    score: float


class OpportunityApproved(BaseEvent):
    mandate_id: str
    supplier_id: str


# -- negotiation.session.v1 --------------------------------------------------

class SessionCreated(BaseEvent):
    mandate_id: str
    supplier_id: str


class OutboundMessageReady(BaseEvent):
    text: str
    offers: list[Offer] = Field(default_factory=list)
    channel: str = "portal_chat"


class SupplierMessageReceived(BaseEvent):
    raw_text: str
    channel: str = "portal_chat"


class AgreementReached(BaseEvent):
    mandate_id: str
    supplier_id: str
    agreed_offer: Offer
    offer_hash: str
    contract_template: str
    supplier_snapshot: dict
    effective_date: date


class SessionTerminal(BaseEvent):
    final_state: str


# -- negotiation.review.v1 ---------------------------------------------------

class HumanReviewRequested(BaseEvent):
    reason: str


class HumanReviewResolved(BaseEvent):
    action: str  # "resume" | "abort"


# -- contract.v1 ---------------------------------------------------------------

class ContractGenerated(BaseEvent):
    document_uri: str
    document_sha256: str
    offer_hash: str


class SignatureRequested(BaseEvent):
    envelope_id: str
    document_uri: str


class SignatureCompleted(BaseEvent):
    envelope_id: str
    document_uri: str


class SignatureDeclined(BaseEvent):
    envelope_id: str
    reason: str


# -- erp.v1 -------------------------------------------------------------------

class ErpWritebackConfirmed(BaseEvent):
    change_document_id: str


class ErpWritebackFailed(BaseEvent):
    error: str


# -- verification -------------------------------------------------------------

class SupplierVerified(BaseEvent):
    supplier_id: str


class SupplierVerificationFailed(BaseEvent):
    supplier_id: str
    reason: str


# -- governance.v1 --------------------------------------------------------------

class MandateActivated(BaseEvent):
    mandate_id: str


class MandatePaused(BaseEvent):
    mandate_id: str
    reason: str


class DriftAlarmRaised(BaseEvent):
    mandate_id: str
    metric: str
    value: float
    threshold: str


# -- audit.v1 -------------------------------------------------------------------

class TurnAudited(BaseEvent):
    record_hash: str
    seq: int
