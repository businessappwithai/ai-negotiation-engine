"""NLU output contract (architecture §7.1).

The ContextVector is the ONLY artifact the LLM contributes to
decision-making, and it carries no authority: the decision core
independently validates every extracted number against the contract space.
"""
from __future__ import annotations

import enum
from decimal import Decimal

from pydantic import BaseModel, Field

from packages.domain.models import TermType


class SupplierIntent(str, enum.Enum):
    ACCEPT = "accept"
    ACCEPT_OPTION = "accept_option"      # picked one MESO option
    COUNTER = "counter"
    REJECT = "reject"
    CLARIFY = "clarify"                  # asked a question
    STALL = "stall"                      # non-committal / delay
    REQUEST_HUMAN = "request_human"
    OFF_TOPIC = "off_topic"


class ExtractedTerm(BaseModel):
    term: TermType
    value: Decimal
    confidence: float = Field(ge=0.0, le=1.0)
    source_span: str                     # verbatim text the value came from


class ContextVector(BaseModel):
    """Structured interpretation of one inbound supplier message."""
    intent: SupplierIntent
    accepted_option_index: int | None = None   # 0-based MESO index, if ACCEPT_OPTION
    extracted_terms: list[ExtractedTerm] = Field(default_factory=list)
    sentiment: float = Field(default=0.0, ge=-1.0, le=1.0)
    posture: str = "neutral"                   # cooperative | competitive | neutral
    constraints_mentioned: list[str] = Field(default_factory=list)
    legal_language_detected: bool = False
    ambiguity_flags: list[str] = Field(default_factory=list)
    model_id: str = "unknown"
    prompt_version: str = "unknown"
