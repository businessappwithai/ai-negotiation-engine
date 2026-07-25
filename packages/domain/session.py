"""Negotiation session aggregate — the unit of long-lived state (architecture §5, §9)."""
from __future__ import annotations

import enum
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from .models import Offer


class SessionState(str, enum.Enum):
    CREATED = "created"
    OUTREACH_SENT = "outreach_sent"
    AWAITING_SUPPLIER = "awaiting_supplier"
    PROCESSING_REPLY = "processing_reply"
    COUNTER_PROPOSED = "counter_proposed"
    ESCALATED_HUMAN = "escalated_human"
    AGREEMENT_REACHED = "agreement_reached"
    CONTRACT_GENERATED = "contract_generated"
    SENT_FOR_SIGNATURE = "sent_for_signature"
    SIGNED = "signed"
    WRITTEN_BACK = "written_back"   # terminal (success)
    DECLINED = "declined"           # terminal (supplier walked away)
    EXPIRED = "expired"             # terminal (deadline passed)
    ABORTED = "aborted"             # terminal (mandate paused/cancelled)


TERMINAL_STATES = frozenset(
    {SessionState.WRITTEN_BACK, SessionState.DECLINED,
     SessionState.EXPIRED, SessionState.ABORTED}
)


class Channel(str, enum.Enum):
    PORTAL_CHAT = "portal_chat"
    EMAIL = "email"


class MessageDirection(str, enum.Enum):
    INBOUND = "inbound"    # supplier -> engine
    OUTBOUND = "outbound"  # engine -> supplier


class TranscriptMessage(BaseModel):
    at: datetime
    direction: MessageDirection
    channel: Channel = Channel.PORTAL_CHAT
    raw_text: str
    offer_ids: list[str] = Field(default_factory=list)  # stable hashes of offers presented


class NegotiationSession(BaseModel):
    """Aggregate root. Persisted after every transition; replayable from the audit log."""
    id: str
    mandate_id: str
    supplier_id: str
    state: SessionState = SessionState.CREATED
    round: int = 0
    max_rounds: int = 12
    created_at: datetime
    deadline: datetime
    transcript: list[TranscriptMessage] = Field(default_factory=list)
    offers_made: list[Offer] = Field(default_factory=list)      # our offers, in order
    supplier_positions: list[Offer] = Field(default_factory=list)
    current_meso: list[Offer] = Field(default_factory=list)     # live option package
    agreed_offer: Offer | None = None
    escalation_reason: str | None = None
    version: int = 0  # optimistic concurrency; bumped on every transition
    # Bounded record of recently-processed inbound event_ids, so a
    # redelivered SupplierMessageReceived (at-least-once bus) doesn't get
    # reprocessed as a new turn once the session is back in
    # AWAITING_SUPPLIER (the state guard alone can't tell a duplicate from
    # a genuinely new message at that point).
    processed_event_ids: list[UUID] = Field(default_factory=list)

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES
