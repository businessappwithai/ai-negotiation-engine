# Autonomous Commercial Negotiation Engine — System Architecture

> **Status:** Draft v0.1 · **Source:** [`ai-negotiation.md`](./ai-negotiation.md) · **Audience:** Engineering
>
> This document translates the product research in `ai-negotiation.md` into a concrete,
> buildable system architecture. It defines the service topology, domain model, core
> algorithms, integration plumbing, and governance controls, and includes structural
> ("plumbing") code intended to be lifted directly into the codebase as the skeleton for
> detailed development.

---

## Table of Contents

1. [Vision & Scope](#1-vision--scope)
2. [Architectural Principles](#2-architectural-principles)
3. [System Overview](#3-system-overview)
4. [Layered Architecture](#4-layered-architecture)
5. [Domain Model](#5-domain-model)
6. [The Negotiation Stack (Playbooks & Flow Components)](#6-the-negotiation-stack)
7. [The AI Engine (Cognitive Pipeline)](#7-the-ai-engine-cognitive-pipeline)
8. [The Decision Core (Utility, Concessions, MESOs)](#8-the-decision-core)
9. [Negotiation Session State Machine](#9-negotiation-session-state-machine)
10. [The Automation Layer (RPA Subsystem)](#10-the-automation-layer-rpa-subsystem)
11. [The Infrastructure Layer (Integrations & Data Plane)](#11-the-infrastructure-layer)
12. [Event-Driven Backbone](#12-event-driven-backbone)
13. [API Surface](#13-api-surface)
14. [Governance, Trust & Audit](#14-governance-trust--audit)
15. [Telemetry & Drift Monitoring](#15-telemetry--drift-monitoring)
16. [Security & Compliance](#16-security--compliance)
17. [Proposed Repository Layout](#17-proposed-repository-layout)
18. [Technology Stack](#18-technology-stack)
19. [Deployment Topology](#19-deployment-topology)
20. [Build Roadmap](#20-build-roadmap)

---

## 1. Vision & Scope

The engine is an **independent decision actor** inside enterprise procurement. It:

- Continuously mines P2P/ERP data to **identify negotiable opportunities** (tail-spend
  contracts, renewals, payment terms, rebates, spot buys).
- **Initiates and conducts multi-turn negotiations** with suppliers over chat and email.
- Computes offers with a **deterministic, policy-bounded decision core** — the LLM never
  decides prices or terms; it only interprets and expresses language ("glass box" design).
- **Executes binding agreements**: generates contracts, routes for e-signature, writes
  results back to the ERP/P2P systems.
- Emits a complete, attributable **audit trail** for every autonomous action.

### In scope (v1)

| Capability | Notes |
|---|---|
| Payment-terms negotiation agent | DPO extension with early-pay discount trade-offs |
| Discount / renewal negotiation agent | Tail-spend SaaS & services renewals, spot buys |
| Rebate negotiation agent | Volume/performance tier setup and enforcement tracking |
| Supplier chat portal + email channel | Web chat is primary; email as async fallback |
| ERP/P2P connectors | SAP Ariba, Coupa, Workday, SAP S/4HANA (adapter pattern) |
| Human-in-the-loop escalation | Exception routing, approval gates, drift rollback |
| Contract generation + e-signature | Template-driven, DocuSign/Adobe Sign adapters |

### Out of scope (v1)

- Direct AI-to-AI (A2A) counterparty negotiation (design for it; do not build it yet).
- Strategic/core-spend sourcing events (RFx, e-auctions).
- Zero-Knowledge-Proof attestation (interfaces stubbed; implementation deferred).

---

## 2. Architectural Principles

1. **Glass box, not black box.** Strict separation of duties: generative models parse and
   phrase natural language; a deterministic rules/optimization core makes every commercial
   decision. No LLM output ever becomes an offer without passing through the decision core
   and the policy guardrails.
2. **Every action is bounded.** Offers are only ever drawn from a pre-approved, closed
   **Contract Space** (per-term min/max bounds + validity constraints) signed off by the
   client before a mandate is activated.
3. **Every action is attributable.** Each agent runs under a verified machine identity;
   every state transition is recorded in an append-only audit log.
4. **Event-driven, session-oriented.** A negotiation is a long-lived, resumable session
   (hours→weeks). All inter-service communication is via events/commands on a broker;
   services are stateless, state lives in the session store.
5. **Determinism is testable.** Given the same session state and supplier input, the
   decision core must produce the same output. This makes negotiations replayable for
   audit and regression testing.
6. **Humans stay in the loop by exception.** Autonomy is the default within bounds;
   ambiguity, out-of-bounds requests, sentiment red flags, and drift alarms route to a
   human review queue.
7. **Integrations are adapters.** No vendor-specific logic outside the connector layer;
   the core speaks only the internal canonical model.

---

## 3. System Overview

```mermaid
flowchart TB
    subgraph External["Enterprise & Supplier World"]
        ERP["ERP / P2P<br/>(Ariba, Coupa, Workday, S/4HANA)"]
        MKT["Market Data<br/>(commodity & price indexes)"]
        SUP["Suppliers<br/>(chat portal / email)"]
        ESIG["E-Signature<br/>(DocuSign / Adobe Sign)"]
    end

    subgraph Engine["Autonomous Commercial Negotiation Engine"]
        subgraph Edge["Edge / Channels"]
            GW["API Gateway"]
            PORTAL["Supplier Portal Service"]
            MAIL["Email Channel Service"]
        end

        subgraph Core["Core Services"]
            OPP["Opportunity Miner"]
            ORCH["Negotiation Orchestrator<br/>(session state machine)"]
            NLU["NLU Service<br/>(LLM: parse → context vector)"]
            DEC["Decision Core<br/>(utility · concessions · MESOs)"]
            NLG["NLG Service<br/>(LLM/scripted outbound)"]
            GUARD["Policy Guardrail Service"]
        end

        subgraph Auto["Automation (RPA)"]
            REQ["Requisition Puller"]
            VER["Supplier Verifier"]
            CONTRACT["Contract Generator"]
            SIGN["Signature Router"]
            WRITE["ERP Write-back"]
        end

        subgraph Platform["Platform"]
            BUS[("Event Bus")]
            DB[("Session & Domain Store")]
            AUDIT[("Append-only Audit Log")]
            TEL["Telemetry & Drift Monitor"]
            HITL["Human Review Console"]
            IDP["Machine Identity & Secrets"]
        end
    end

    ERP <--> OPP
    ERP <--> WRITE
    MKT --> DEC
    SUP <--> PORTAL
    SUP <--> MAIL
    PORTAL --> ORCH
    MAIL --> ORCH
    ORCH --> NLU --> DEC --> NLG --> ORCH
    DEC <--> GUARD
    ORCH <--> BUS
    Auto <--> BUS
    Core --> AUDIT
    Core --> TEL
    TEL --> HITL
    CONTRACT --> ESIG --> SIGN
```

**Read path of one negotiation turn:** supplier message → channel service → orchestrator
→ NLU (structured context vector) → decision core (bounded counter-offer / MESO set /
accept / escalate) → guardrails (hard validation) → NLG (natural-language rendering from
approved scripts) → channel service → supplier. Every hop emits audit + telemetry events.

---

## 4. Layered Architecture

Mirrors the four pillars in the source document:

| # | Layer | Responsibility | Services |
|---|---|---|---|
| 1 | **Negotiation Stack** | Strategy library: playbooks, flow components, argumentation models, per-mandate configuration | `playbook-registry`, mandate config in Domain Store |
| 2 | **AI Engine** | Cognition: NLU extraction, decision optimization, NLG rendering | `nlu-service`, `decision-core`, `nlg-service`, `guardrail-service` |
| 3 | **Automation Layer (RPA)** | Administrative workflows: requisition pull, supplier verification, contract generation, signature routing, ERP write-back | `automation-workers` |
| 4 | **Infrastructure Layer** | Data plane, connectors, market indexes, identity, audit, SOC 2 controls | `connector-hub`, `market-data`, `audit-log`, `identity` |

Dependency rule: **layers 1–3 depend only on the canonical domain model (§5) and the
event contracts (§12), never on connector-specific types.**

---

## 5. Domain Model

Canonical entities, expressed as Python (`pydantic`) models. These are the single source
of truth for service payloads; other languages generate bindings from the same JSON
Schema export.

```python
# packages/domain/models.py
"""Canonical domain model for the negotiation engine.

All services communicate exclusively in these types (or events wrapping them).
Connector adapters translate vendor payloads (Ariba, Coupa, ...) into these.
"""
from __future__ import annotations

import enum
from datetime import datetime, date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Identifiers
# ---------------------------------------------------------------------------

class TenantId(str): ...
class SupplierId(str): ...
class MandateId(str): ...
class SessionId(str): ...
class AgentIdentityId(str): ...   # verified machine identity (§14)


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


class Supplier(BaseModel):
    id: SupplierId
    tenant_id: TenantId
    erp_vendor_ids: dict[str, str]          # {"ariba": "V-123", "s4hana": "0000456"}
    legal_name: str
    contacts: list[SupplierContact]
    category: SpendCategory
    annual_spend: Decimal
    current_payment_terms_days: int          # e.g. 30 for Net-30
    country: str
    risk_flags: list[str] = []               # sanctions, KYC gaps, etc.


class SupplierContact(BaseModel):
    name: str
    email: str
    role: str | None = None
    verified: bool = False                   # set by the Supplier Verifier worker


# ---------------------------------------------------------------------------
# Negotiable terms & the bounded Contract Space
# ---------------------------------------------------------------------------

class TermType(str, enum.Enum):
    UNIT_PRICE_DISCOUNT_PCT = "unit_price_discount_pct"
    PAYMENT_TERMS_DAYS = "payment_terms_days"          # DPO
    EARLY_PAY_DISCOUNT_PCT = "early_pay_discount_pct"
    REBATE_TIER_PCT = "rebate_tier_pct"
    REBATE_VOLUME_THRESHOLD = "rebate_volume_threshold"
    CONTRACT_LENGTH_MONTHS = "contract_length_months"
    SLA_CREDIT_PCT = "sla_credit_pct"
    SHIPPING_LIABILITY_LIMIT = "shipping_liability_limit"
    PREFERRED_VENDOR_STATUS = "preferred_vendor_status"  # boolean-ish term


class TermBound(BaseModel):
    """Closed bounds for a single negotiable variable.

    ``reservation`` is the walk-away value (BATNA edge, utility 0.0);
    ``target`` is the ideal strategic outcome (utility 1.0).
    """
    term: TermType
    reservation: Decimal
    target: Decimal
    step: Decimal                            # smallest concession granularity
    weight: Decimal                          # w_i; all weights in a mandate sum to 1

    def contains(self, value: Decimal) -> bool:
        lo, hi = sorted((self.reservation, self.target))
        return lo <= value <= hi


class ContractSpace(BaseModel):
    """The complete, pre-approved space of offers the agent may make.

    Nothing outside this space can ever be proposed or accepted; the
    Guardrail Service enforces this as a hard invariant (§14).
    """
    bounds: list[TermBound]
    joint_constraints: list[str] = []        # CEL/JSONLogic expressions across terms,
                                             # e.g. "payment_terms_days >= 60 implies
                                             #       early_pay_discount_pct <= 1.5"

    def term_bound(self, term: TermType) -> TermBound:
        return next(b for b in self.bounds if b.term == term)


class Offer(BaseModel):
    """A concrete assignment of every negotiable term — one point x⃗ in the space."""
    terms: dict[TermType, Decimal]
    utility: Decimal | None = None           # U(x⃗) as computed by the decision core
    rationale_key: str | None = None         # links to argumentation model used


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
    PENDING_APPROVAL = "pending_approval"    # awaits human sign-off on Contract Space
    ACTIVE = "active"
    PAUSED = "paused"                        # e.g. drift alarm rollback (§15)
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class Mandate(BaseModel):
    """A signed-off authorization for the engine to negotiate a scope of spend."""
    id: MandateId
    tenant_id: TenantId
    kind: MandateKind
    status: MandateStatus
    playbook_id: str                         # which Negotiation Stack playbook to run
    supplier_ids: list[SupplierId]           # cohort (may be thousands)
    contract_space: ContractSpace
    valid_until: date
    approver: str                            # human who signed off the space
    agent_identity: AgentIdentityId
    escalation_policy_id: str
```

```python
# packages/domain/session.py
"""Negotiation session aggregate — the unit of long-lived state."""
from __future__ import annotations

import enum
from datetime import datetime

from pydantic import BaseModel

from .models import (Mandate, Offer, SessionId, Supplier, SupplierId, TermType)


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
    WRITTEN_BACK = "written_back"            # terminal (success)
    DECLINED = "declined"                    # terminal (supplier walked away)
    EXPIRED = "expired"                      # terminal (deadline passed)
    ABORTED = "aborted"                      # terminal (mandate paused/cancelled)


class Channel(str, enum.Enum):
    PORTAL_CHAT = "portal_chat"
    EMAIL = "email"


class MessageDirection(str, enum.Enum):
    INBOUND = "inbound"    # supplier → engine
    OUTBOUND = "outbound"  # engine → supplier


class TranscriptMessage(BaseModel):
    at: datetime
    direction: MessageDirection
    channel: Channel
    raw_text: str
    context_vector_id: str | None = None     # inbound: link to NLU extraction
    offer_ids: list[str] = []                # outbound: MESO options presented


class NegotiationSession(BaseModel):
    """Aggregate root. Persisted after every transition; replayable from events."""
    id: SessionId
    mandate_id: str
    supplier_id: SupplierId
    state: SessionState
    round: int = 0                            # bargaining round counter
    max_rounds: int = 12
    deadline: datetime
    transcript: list[TranscriptMessage] = []
    offers_made: list[Offer] = []             # engine's own offers, in order
    supplier_positions: list[Offer] = []      # inferred supplier asks, in order
    current_meso: list[Offer] = []            # the live 3-option package, if any
    agreed_offer: Offer | None = None
    escalation_reason: str | None = None
    version: int = 0                          # optimistic concurrency
```

**Storage:** PostgreSQL. Sessions and mandates as JSONB-backed aggregates with relational
indexes on `(tenant_id, state, deadline)`; transcript messages and offers also normalized
into side tables for analytics. The event log (§12) is the source of truth; aggregates
are the current-state projection.

---

## 6. The Negotiation Stack

The strategy library. A **playbook** is a versioned, declarative bundle of flow
components that configures the orchestrator and decision core for one scenario type
(spot-buy, renewal, freight rates, payment terms…).

```yaml
# playbooks/payment_terms_v1.yaml
id: payment_terms_v1
kind: payment_terms
description: >
  Extend DPO across a tail-spend supplier cohort, trading early-pay
  discount triggers for longer terms.
flow:
  opening:
    script: scripts/payment_terms/opening.j2      # legally approved template
    tone: collaborative
  argumentation_models:                            # commodity/context-based reasoning
    - id: working_capital_mutual_benefit
    - id: early_pay_liquidity_offer
    - id: market_index_reference                   # cites index data from market-data svc
  concession_strategy:
    type: time_decay                               # boulware-style: concede slowly early
    curve_exponent: 3.0
    min_acceptable_utility: 0.35                   # never accept below this U(x⃗)
  meso:
    enabled: true
    options_per_round: 3
    min_utility_spread: 0.0                        # options must be U-equivalent
    max_term_overlap: 1                            # options must differ on ≥ n-1 terms
  escalation:
    triggers:
      - supplier_requests_human
      - sentiment_below: -0.6
      - out_of_bounds_ask
      - round_exceeds: 12
      - legal_language_detected
  closing:
    contract_template: templates/payment_terms_amendment_v2.docx
    signature_flow: standard_two_party
```

```python
# services/playbook_registry/registry.py
"""Loads, validates and versions playbooks; serves them to the orchestrator."""
from __future__ import annotations

from packages.domain.models import MandateKind
from pydantic import BaseModel


class ConcessionStrategyCfg(BaseModel):
    type: str                     # "time_decay" | "tit_for_tat" | "fixed_ladder"
    curve_exponent: float = 1.0
    min_acceptable_utility: float


class MesoCfg(BaseModel):
    enabled: bool = True
    options_per_round: int = 3
    min_utility_spread: float = 0.0
    max_term_overlap: int = 1


class EscalationCfg(BaseModel):
    triggers: list[dict | str]


class Playbook(BaseModel):
    id: str
    kind: MandateKind
    opening_script: str
    argumentation_models: list[str]
    concession: ConcessionStrategyCfg
    meso: MesoCfg
    escalation: EscalationCfg
    contract_template: str


class PlaybookRegistry:
    """In v1 playbooks ship as YAML in the repo, validated at CI time and
    loaded read-only at boot. Later: DB-backed with per-tenant overrides."""

    def __init__(self, playbook_dir: str) -> None:
        self._playbooks: dict[str, Playbook] = {}
        self._load(playbook_dir)

    def get(self, playbook_id: str) -> Playbook:
        return self._playbooks[playbook_id]

    def _load(self, playbook_dir: str) -> None:
        ...  # parse YAML → Playbook, fail fast on schema errors
```

---

## 7. The AI Engine (Cognitive Pipeline)

The three-stage pipeline enforces the generative/deterministic separation of duties.

```
 supplier text ──► [ NLU (LLM) ] ──► ContextVector ──► [ DECISION CORE ] ──► Decision ──► [ NLG ] ──► outbound text
                    interprets            (typed,        deterministic          (typed)      renders from
                    only; no             validated)      math + policy;                      approved scripts;
                    authority                            sole authority                      no authority
```

### 7.1 NLU Service — inbound interpretation

The LLM's **only** job on the inbound path: turn unstructured supplier text into a
validated, typed `ContextVector`. It is called with structured-output constraints and its
result is schema-validated before anything downstream sees it.

```python
# services/nlu/contracts.py
from __future__ import annotations

import enum
from decimal import Decimal

from packages.domain.models import TermType
from pydantic import BaseModel, Field


class SupplierIntent(str, enum.Enum):
    ACCEPT = "accept"
    ACCEPT_OPTION = "accept_option"          # picked one MESO option
    COUNTER = "counter"
    REJECT = "reject"
    CLARIFY = "clarify"                      # asked a question
    STALL = "stall"                          # non-committal / delay
    REQUEST_HUMAN = "request_human"
    OFF_TOPIC = "off_topic"


class ExtractedTerm(BaseModel):
    term: TermType
    value: Decimal
    confidence: float = Field(ge=0.0, le=1.0)
    source_span: str                         # verbatim text the value came from


class ContextVector(BaseModel):
    """Structured interpretation of one inbound supplier message.

    This is the ONLY artifact the LLM contributes to decision-making, and it
    carries no authority: the decision core independently validates every
    extracted number against the transcript and the contract space.
    """
    intent: SupplierIntent
    accepted_option_index: int | None = None  # which MESO option, if intent=ACCEPT_OPTION
    extracted_terms: list[ExtractedTerm] = []
    sentiment: float = Field(ge=-1.0, le=1.0)
    posture: str                              # "cooperative" | "competitive" | "neutral"
    constraints_mentioned: list[str] = []     # e.g. "cash flow pressure in Q3"
    legal_language_detected: bool = False
    ambiguity_flags: list[str] = []           # anything the parser was unsure about
    model_id: str                             # which LLM produced this
    prompt_version: str
```

```python
# services/nlu/service.py
from __future__ import annotations

from packages.domain.session import NegotiationSession
from .contracts import ContextVector


class NluService:
    """Wraps the LLM provider. Stateless; all context passed per-call."""

    def __init__(self, llm_client, prompt_store, schema_validator) -> None:
        self._llm = llm_client
        self._prompts = prompt_store          # versioned prompt templates
        self._validate = schema_validator

    async def interpret(
        self,
        session: NegotiationSession,
        inbound_text: str,
    ) -> ContextVector:
        """Parse supplier text into a ContextVector.

        Contract:
        - MUST return schema-valid output or raise NluParseError (→ retry,
          then escalate to human; never guess).
        - MUST NOT be given tools, write access, or the contract space
          bounds (it cannot leak what it does not know).
        """
        prompt = self._prompts.render(
            "nlu/interpret",
            transcript_tail=session.transcript[-6:],
            current_meso=session.current_meso,
            inbound_text=inbound_text,
        )
        raw = await self._llm.structured_completion(
            prompt, output_schema=ContextVector.model_json_schema()
        )
        return self._validate(ContextVector, raw)
```

> **Key security property:** the NLU prompt context deliberately excludes reservation
> values, weights, and bounds. A prompt-injection attack in supplier text can at worst
> corrupt the *interpretation*, which the deterministic core then rejects — it can never
> exfiltrate limits the model was never shown, and never authorize a concession.

### 7.2 NLG Service — outbound rendering

```python
# services/nlg/service.py
from __future__ import annotations

from packages.domain.models import Offer
from services.decision.contracts import Decision


class NlgService:
    """Renders decisions into supplier-facing language.

    Two modes per playbook:
    - scripted: Jinja templates only (legally approved verbatim text)
    - generative: LLM paraphrases WITHIN a template scaffold; output is
      post-checked so that every number in the text exactly matches the
      decision's offer terms (no hallucinated figures can ship).
    """

    def __init__(self, llm_client, template_store, number_checker) -> None: ...

    async def render(self, decision: Decision, argumentation_context: dict) -> str:
        text = await self._compose(decision, argumentation_context)
        self._number_checker.assert_terms_match(text, decision.offers)
        return text
```

The `number_checker` is a small deterministic verifier: it extracts all numerals/
percentages/dates from the candidate text and asserts a 1:1 match to the decision
payload. **Any mismatch fails closed** (falls back to fully scripted rendering).

---

## 8. The Decision Core

Pure, deterministic, dependency-free library (`packages/decision/`) + a thin service
wrapper. This is the heart of the system and the primary target for unit testing,
property testing, and audit replay.

### 8.1 Multi-objective utility

Implements `U(x⃗) = Σ wᵢ·fᵢ(xᵢ)` with normalized per-term scaling.

```python
# packages/decision/utility.py
from __future__ import annotations

from decimal import Decimal

from packages.domain.models import ContractSpace, Offer, TermBound, TermType


def term_utility(bound: TermBound, value: Decimal) -> Decimal:
    """f_i(x_i): linear map, reservation → 0.0, target → 1.0.

    Direction-agnostic: works whether target > reservation (e.g. payment
    days we want to raise) or target < reservation (e.g. discount we want
    to deepen — inverted axes are captured by the bound itself).
    Nonlinear shapes plug in later via bound.curve (v2).
    """
    span = bound.target - bound.reservation
    if span == 0:
        return Decimal(1)
    u = (value - bound.reservation) / span
    return max(Decimal(0), min(Decimal(1), u))


def offer_utility(space: ContractSpace, offer: Offer) -> Decimal:
    """U(x⃗) = Σ w_i · f_i(x_i). Requires a value for every bound term."""
    total = Decimal(0)
    for bound in space.bounds:
        value = offer.terms[bound.term]
        total += bound.weight * term_utility(bound, value)
    return total


def is_within_space(space: ContractSpace, offer: Offer) -> bool:
    """Hard feasibility: every term in-bounds AND all joint constraints hold."""
    for bound in space.bounds:
        if bound.term not in offer.terms:
            return False
        if not bound.contains(offer.terms[bound.term]):
            return False
    return _joint_constraints_hold(space, offer)


def _joint_constraints_hold(space: ContractSpace, offer: Offer) -> bool:
    ...  # evaluate CEL/JSONLogic expressions against offer.terms
```

### 8.2 Concession scheduling

```python
# packages/decision/concession.py
from __future__ import annotations

from decimal import Decimal


class ConcessionSchedule:
    """Maps negotiation progress → the utility level the engine demands.

    time_decay (Boulware): hold near target early, concede toward the
    floor as rounds/deadline are consumed:

        demanded_U(t) = floor + (1 - floor) * (1 - t^e)

    where t ∈ [0,1] is progress (round/max_rounds, or elapsed/deadline),
    e = curve_exponent (e > 1 ⇒ tough early), floor = min_acceptable_utility.
    """

    def __init__(self, floor: Decimal, curve_exponent: Decimal) -> None:
        self.floor = floor
        self.e = curve_exponent

    def demanded_utility(self, progress: Decimal) -> Decimal:
        progress = max(Decimal(0), min(Decimal(1), progress))
        return self.floor + (Decimal(1) - self.floor) * (Decimal(1) - progress ** self.e)
```

### 8.3 MESO generation

```python
# packages/decision/meso.py
"""Multiple Equivalent Simultaneous Offers.

Given a demanded utility level U*, produce k offers with
U(x⃗₁) ≈ U(x⃗₂) ≈ ... ≈ U(x⃗ₖ) ≈ U*  that trade different terms against
each other, so the supplier self-selects along their own preferences.
"""
from __future__ import annotations

from decimal import Decimal
from itertools import product

from packages.domain.models import ContractSpace, Offer
from .utility import is_within_space, offer_utility


def enumerate_lattice(space: ContractSpace) -> list[Offer]:
    """All feasible offers on the step-grid of the contract space.

    Tail-spend spaces are small (≤ 5 terms × ≤ ~50 steps), so exhaustive
    enumeration is tractable and — critically — auditable. If a space
    exceeds the lattice budget, mandate approval fails with a clear error
    rather than silently switching to a heuristic.
    """
    axes = []
    for b in space.bounds:
        lo, hi = sorted((b.reservation, b.target))
        steps = []
        v = lo
        while v <= hi:
            steps.append(v)
            v += b.step
        axes.append([(b.term, s) for s in steps])
    lattice = [Offer(terms=dict(combo)) for combo in product(*axes)]
    return [o for o in lattice if is_within_space(space, o)]


def generate_meso(
    space: ContractSpace,
    lattice: list[Offer],
    demanded_utility: Decimal,
    supplier_signal: dict | None,      # inferred supplier preferences (posture, asks)
    k: int = 3,
    tolerance: Decimal = Decimal("0.02"),
    min_term_diversity: int = 2,
) -> list[Offer]:
    """Pick k offers within ±tolerance of U*, maximizing pairwise term
    diversity, tilted toward dimensions the supplier has shown they value.

    Deterministic: sorting keys are total-ordered; same inputs ⇒ same MESO.
    """
    band = [o for o in lattice
            if abs(offer_utility(space, o) - demanded_utility) <= tolerance]
    if len(band) < k:
        band = _nearest_by_utility(space, lattice, demanded_utility, need=k * 4)
    return _select_diverse(band, k, min_term_diversity, supplier_signal)


def _nearest_by_utility(space, lattice, u_star, need): ...
def _select_diverse(band, k, min_term_diversity, supplier_signal): ...
```

### 8.4 The decision function

```python
# services/decision/contracts.py
from __future__ import annotations

import enum

from packages.domain.models import Offer
from pydantic import BaseModel


class DecisionAction(str, enum.Enum):
    ACCEPT = "accept"                  # supplier's position clears demanded utility
    PROPOSE_MESO = "propose_meso"      # present k equivalent options
    COUNTER_SINGLE = "counter_single"  # single counter (MESO disabled/exhausted)
    HOLD = "hold"                      # restate current offer (supplier stalling)
    CLARIFY = "clarify"                # answer question, no new offer
    ESCALATE = "escalate"              # route to human review queue
    WALK_AWAY = "walk_away"            # politely end (below floor, rounds exhausted)


class Decision(BaseModel):
    action: DecisionAction
    offers: list[Offer] = []            # 1 for counter/accept, k for MESO
    escalation_reason: str | None = None
    argumentation_model_id: str | None = None
    inputs_hash: str                    # sha256 of (session_state, context_vector)
                                        # → replayability & audit (§14)
```

```python
# services/decision/engine.py
from __future__ import annotations

from decimal import Decimal

from packages.decision.concession import ConcessionSchedule
from packages.decision.meso import enumerate_lattice, generate_meso
from packages.decision.utility import is_within_space, offer_utility
from packages.domain.models import Mandate, Offer
from packages.domain.session import NegotiationSession
from services.nlu.contracts import ContextVector, SupplierIntent
from services.playbook_registry.registry import Playbook
from .contracts import Decision, DecisionAction


class DecisionEngine:
    """Deterministic. No I/O, no clock, no randomness — progress/time are
    inputs. This is the ONLY component with authority over commercial terms."""

    def decide(
        self,
        mandate: Mandate,
        playbook: Playbook,
        session: NegotiationSession,
        ctx: ContextVector,
        progress: Decimal,          # computed by orchestrator: rounds & deadline
    ) -> Decision:
        space = mandate.contract_space

        # 1. Escalation triggers always win.
        if reason := self._escalation_trigger(playbook, session, ctx):
            return Decision(action=DecisionAction.ESCALATE,
                            escalation_reason=reason,
                            inputs_hash=self._hash(session, ctx))

        # 2. Supplier accepted one of our live options → verify & accept.
        if ctx.intent in (SupplierIntent.ACCEPT, SupplierIntent.ACCEPT_OPTION):
            accepted = self._resolve_accepted_offer(session, ctx)
            if accepted and is_within_space(space, accepted):
                return Decision(action=DecisionAction.ACCEPT, offers=[accepted],
                                inputs_hash=self._hash(session, ctx))
            return Decision(action=DecisionAction.ESCALATE,
                            escalation_reason="acceptance ambiguous or out of space",
                            inputs_hash=self._hash(session, ctx))

        # 3. Supplier countered → score their ask against the schedule.
        schedule = ConcessionSchedule(
            floor=Decimal(str(playbook.concession.min_acceptable_utility)),
            curve_exponent=Decimal(str(playbook.concession.curve_exponent)),
        )
        demanded = schedule.demanded_utility(progress)

        if ctx.intent == SupplierIntent.COUNTER:
            supplier_offer = self._offer_from_context(session, ctx)
            if supplier_offer and is_within_space(space, supplier_offer) \
                    and offer_utility(space, supplier_offer) >= demanded:
                return Decision(action=DecisionAction.ACCEPT, offers=[supplier_offer],
                                inputs_hash=self._hash(session, ctx))

        # 4. Otherwise generate the next MESO at the demanded utility level.
        if session.round >= session.max_rounds:
            return Decision(action=DecisionAction.WALK_AWAY,
                            inputs_hash=self._hash(session, ctx))

        lattice = enumerate_lattice(space)   # cached per-mandate in practice
        meso = generate_meso(
            space, lattice, demanded,
            supplier_signal=self._supplier_signal(session, ctx),
            k=playbook.meso.options_per_round,
        )
        return Decision(
            action=DecisionAction.PROPOSE_MESO,
            offers=meso,
            argumentation_model_id=self._pick_argument(playbook, ctx),
            inputs_hash=self._hash(session, ctx),
        )

    # -- helpers ------------------------------------------------------------
    def _escalation_trigger(self, playbook, session, ctx) -> str | None:
        if ctx.intent == SupplierIntent.REQUEST_HUMAN:
            return "supplier_requests_human"
        if ctx.legal_language_detected:
            return "legal_language_detected"
        if ctx.ambiguity_flags and any(t.confidence < 0.7 for t in ctx.extracted_terms):
            return "low_confidence_extraction"
        ...  # sentiment threshold, out-of-bounds ask, round limit per playbook cfg
        return None

    def _resolve_accepted_offer(self, session, ctx) -> Offer | None:
        """An acceptance is only valid against offers WE actually made —
        never against numbers the NLU extracted from supplier text alone."""
        if ctx.accepted_option_index is not None and session.current_meso:
            idx = ctx.accepted_option_index
            if 0 <= idx < len(session.current_meso):
                return session.current_meso[idx]
        if len(session.current_meso) == 1:
            return session.current_meso[0]
        return None

    def _offer_from_context(self, session, ctx) -> Offer | None:
        """Merge extracted terms over our last offer to form the supplier's
        implied full position; None if required terms are missing."""
        ...

    def _supplier_signal(self, session, ctx) -> dict: ...
    def _pick_argument(self, playbook, ctx) -> str: ...
    def _hash(self, session, ctx) -> str: ...
```

### 8.5 Guardrail Service — defense in depth

Even though the decision core is bounded by construction, a **separate** service
re-validates every outbound decision. Two independent implementations must agree before
anything reaches a supplier.

```python
# services/guardrail/service.py
class GuardrailService:
    """Final hard gate before any outbound commercial communication.

    Independent re-implementation of feasibility checking (different code
    path from packages/decision) so a single bug cannot both produce and
    approve an out-of-bounds offer.
    """

    def check(self, mandate, session, decision) -> GuardrailVerdict:
        checks = [
            self._every_offer_in_space(mandate.contract_space, decision.offers),
            self._mandate_active_and_unexpired(mandate),
            self._session_not_terminal(session),
            self._monotonic_concessions(session, decision),   # never retract value
            self._rate_limits(mandate, session),              # rounds/day, spend caps
            self._identity_valid(mandate.agent_identity),
        ]
        return GuardrailVerdict.combine(checks)   # any failure ⇒ block + escalate
```

---

## 9. Negotiation Session State Machine

The orchestrator owns the lifecycle. Transitions are event-sourced; illegal transitions
raise and route to human review.

```mermaid
stateDiagram-v2
    [*] --> CREATED: OpportunityApproved
    CREATED --> OUTREACH_SENT: opening rendered & delivered
    OUTREACH_SENT --> AWAITING_SUPPLIER
    AWAITING_SUPPLIER --> PROCESSING_REPLY: SupplierMessageReceived
    PROCESSING_REPLY --> COUNTER_PROPOSED: Decision=PROPOSE_MESO/COUNTER/HOLD/CLARIFY
    PROCESSING_REPLY --> AGREEMENT_REACHED: Decision=ACCEPT
    PROCESSING_REPLY --> ESCALATED_HUMAN: Decision=ESCALATE / guardrail block
    PROCESSING_REPLY --> DECLINED: Decision=WALK_AWAY / supplier REJECT
    COUNTER_PROPOSED --> AWAITING_SUPPLIER
    ESCALATED_HUMAN --> AWAITING_SUPPLIER: human resolves & resumes
    ESCALATED_HUMAN --> ABORTED: human cancels
    AWAITING_SUPPLIER --> EXPIRED: deadline timer fires
    AGREEMENT_REACHED --> CONTRACT_GENERATED: ContractGenerated
    CONTRACT_GENERATED --> SENT_FOR_SIGNATURE: SignatureRequested
    SENT_FOR_SIGNATURE --> SIGNED: SignatureCompleted
    SENT_FOR_SIGNATURE --> ESCALATED_HUMAN: signature declined/redlined
    SIGNED --> WRITTEN_BACK: ErpWritebackConfirmed
    WRITTEN_BACK --> [*]
    DECLINED --> [*]
    EXPIRED --> [*]
    ABORTED --> [*]
```

```python
# services/orchestrator/machine.py
from __future__ import annotations

from packages.domain.session import NegotiationSession, SessionState as S

LEGAL_TRANSITIONS: dict[S, set[S]] = {
    S.CREATED:            {S.OUTREACH_SENT, S.ABORTED},
    S.OUTREACH_SENT:      {S.AWAITING_SUPPLIER, S.ABORTED},
    S.AWAITING_SUPPLIER:  {S.PROCESSING_REPLY, S.EXPIRED, S.ABORTED},
    S.PROCESSING_REPLY:   {S.COUNTER_PROPOSED, S.AGREEMENT_REACHED,
                           S.ESCALATED_HUMAN, S.DECLINED, S.ABORTED},
    S.COUNTER_PROPOSED:   {S.AWAITING_SUPPLIER, S.ABORTED},
    S.ESCALATED_HUMAN:    {S.AWAITING_SUPPLIER, S.ABORTED},
    S.AGREEMENT_REACHED:  {S.CONTRACT_GENERATED, S.ESCALATED_HUMAN, S.ABORTED},
    S.CONTRACT_GENERATED: {S.SENT_FOR_SIGNATURE, S.ESCALATED_HUMAN, S.ABORTED},
    S.SENT_FOR_SIGNATURE: {S.SIGNED, S.ESCALATED_HUMAN, S.ABORTED},
    S.SIGNED:             {S.WRITTEN_BACK, S.ESCALATED_HUMAN},
}


class IllegalTransition(Exception): ...


def transition(session: NegotiationSession, to: S) -> NegotiationSession:
    if to not in LEGAL_TRANSITIONS.get(session.state, set()):
        raise IllegalTransition(f"{session.state} → {to} (session {session.id})")
    session.state = to
    session.version += 1
    return session
```

```python
# services/orchestrator/handlers.py
"""Turn handler: the one place the cognitive pipeline is wired together."""
from __future__ import annotations


class TurnHandler:
    def __init__(self, repo, nlu, decision_engine, guardrails, nlg,
                 playbooks, bus, audit) -> None: ...

    async def on_supplier_message(self, event: "SupplierMessageReceived") -> None:
        session = await self.repo.load(event.session_id, expected_version=None)
        mandate = await self.repo.load_mandate(session.mandate_id)
        playbook = self.playbooks.get(mandate.playbook_id)

        transition(session, S.PROCESSING_REPLY)
        session.transcript.append(event.as_transcript_message())

        ctx = await self.nlu.interpret(session, event.raw_text)
        decision = self.decision_engine.decide(
            mandate, playbook, session, ctx, progress=self._progress(session))

        verdict = self.guardrails.check(mandate, session, decision)
        if not verdict.ok:
            decision = decision.to_escalation(verdict.reason)

        await self.audit.record_turn(session, ctx, decision, verdict)

        match decision.action:
            case DecisionAction.ACCEPT:
                session.agreed_offer = decision.offers[0]
                transition(session, S.AGREEMENT_REACHED)
                await self.bus.publish(AgreementReached.from_session(session))
            case DecisionAction.PROPOSE_MESO | DecisionAction.COUNTER_SINGLE \
                 | DecisionAction.HOLD | DecisionAction.CLARIFY:
                text = await self.nlg.render(decision, self._arg_ctx(mandate, ctx))
                session.current_meso = decision.offers or session.current_meso
                session.round += 1
                transition(session, S.COUNTER_PROPOSED)
                await self.bus.publish(OutboundMessageReady(
                    session_id=session.id, text=text, offers=decision.offers))
                transition(session, S.AWAITING_SUPPLIER)
            case DecisionAction.ESCALATE:
                session.escalation_reason = decision.escalation_reason
                transition(session, S.ESCALATED_HUMAN)
                await self.bus.publish(HumanReviewRequested.from_session(session))
            case DecisionAction.WALK_AWAY:
                text = await self.nlg.render(decision, self._arg_ctx(mandate, ctx))
                transition(session, S.DECLINED)
                await self.bus.publish(OutboundMessageReady(
                    session_id=session.id, text=text, offers=[]))

        await self.repo.save(session)   # optimistic-concurrency guarded
```

**Concurrency model:** one active turn per session, enforced with a per-session
distributed lock + optimistic `version` check on save. Sessions are independent, so the
fleet scales horizontally to the "10,000 concurrent negotiations" requirement by
partitioning the bus on `session_id`.

---

## 10. The Automation Layer (RPA Subsystem)

Idempotent workers consuming bus events. Each is a thin orchestration around connectors.

| Worker | Trigger event | Action | Emits |
|---|---|---|---|
| `RequisitionPuller` | schedule / `MandateActivated` | pull open reqs & contracts from P2P for the mandate cohort | `OpportunityCandidateFound` |
| `SupplierVerifier` | `SessionCreated` | verify contact identity/email, sanctions & KYC flags | `SupplierVerified` / `SupplierVerificationFailed` |
| `ContractGenerator` | `AgreementReached` | fill contract template with agreed terms; store PDF | `ContractGenerated` |
| `SignatureRouter` | `ContractGenerated` | create e-sign envelope, both parties; poll/webhook status | `SignatureCompleted` / `SignatureDeclined` |
| `ErpWriteback` | `SignatureCompleted` | update vendor master payment terms / contract record in ERP & P2P | `ErpWritebackConfirmed` |

```python
# services/automation/workers/contract_generator.py
class ContractGeneratorWorker:
    """AgreementReached → filled contract document.

    Idempotency: keyed on (session_id, agreed_offer_hash); re-delivery of
    the event re-emits the prior ContractGenerated instead of regenerating.
    """

    async def handle(self, event: AgreementReached) -> None:
        if existing := await self.store.find(event.session_id, event.offer_hash):
            await self.bus.publish(ContractGenerated.from_existing(existing))
            return
        template = self.templates.load(event.contract_template)
        doc = template.fill(
            supplier=event.supplier_snapshot,
            terms=event.agreed_offer.terms,
            effective_date=event.effective_date,
        )
        stored = await self.store.put_pdf(event.session_id, doc)
        await self.bus.publish(ContractGenerated(
            session_id=event.session_id, document_uri=stored.uri,
            document_sha256=stored.sha256))
```

---

## 11. The Infrastructure Layer

### 11.1 Connector Hub (ERP / P2P adapters)

```python
# packages/connectors/base.py
from __future__ import annotations

from abc import ABC, abstractmethod

from packages.domain.models import Supplier, TenantId


class ProcurementConnector(ABC):
    """Canonical interface every ERP/P2P adapter implements.

    Adapters own: auth (OAuth2/SAML/API-key via the secrets service), rate
    limiting, retry/backoff, pagination, and translation vendor ⇄ canonical.
    The core never sees a vendor payload.
    """

    vendor: str  # "ariba" | "coupa" | "workday" | "s4hana"

    @abstractmethod
    async def list_suppliers(self, tenant: TenantId, cursor: str | None
                             ) -> tuple[list[Supplier], str | None]: ...

    @abstractmethod
    async def list_open_contracts(self, tenant: TenantId, supplier_ids: list[str]): ...

    @abstractmethod
    async def get_spend_history(self, tenant: TenantId, supplier_id: str,
                                months: int): ...

    @abstractmethod
    async def update_payment_terms(self, tenant: TenantId, supplier_id: str,
                                   new_terms_days: int, contract_ref: str) -> str:
        """Write-back. Returns the vendor-side change document id (audit)."""

    @abstractmethod
    async def attach_contract_document(self, tenant: TenantId, contract_ref: str,
                                       document_uri: str) -> str: ...
```

Concrete adapters: `connectors/ariba.py`, `connectors/coupa.py`, `connectors/workday.py`,
`connectors/s4hana.py`. Each ships with a contract-test suite run against vendor
sandboxes in CI; a `connectors/fake.py` in-memory implementation backs all engine tests.

### 11.2 Market Data Service

Feeds the argumentation layer (index-referenced persuasion) and opportunity scoring.

```python
# services/market_data/service.py
class MarketDataService:
    """Caches commodity/price indexes; exposes point-in-time reads so that
    an argument rendered on date D is reproducible in audit replay."""

    async def index_value(self, index_id: str, as_of: date) -> Decimal: ...
    async def trend(self, index_id: str, months: int) -> list[tuple[date, Decimal]]: ...
```

### 11.3 Opportunity Miner

```python
# services/opportunity/miner.py
class OpportunityMiner:
    """Scores the supplier base for negotiable value; the top of the funnel.

    v1 scoring is transparent and rule-based (auditable):
      score = spend_weight * annual_spend_norm
            + terms_gap_weight * (target_dpo - current_dpo)_norm
            + renewal_proximity_weight * renewal_window_norm
            - risk_penalty(risk_flags)
    Candidates above threshold become draft sessions under an active
    mandate; below-threshold suppliers are reported, not contacted.
    """

    async def scan(self, mandate: Mandate) -> list[OpportunityCandidate]: ...
```

---

## 12. Event-Driven Backbone

**Broker:** Kafka (or Redpanda). Topics partitioned by `session_id` (ordering per
session) or `tenant_id` (batch/fan-out). All events share an envelope; payloads are the
canonical domain types. Events are the system of record — the audit log and all
projections derive from them.

```python
# packages/events/envelope.py
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from pydantic import BaseModel, Field


class EventEnvelope(BaseModel):
    event_id: UUID = Field(default_factory=uuid4)
    event_type: str                    # "negotiation.supplier_message_received.v1"
    occurred_at: datetime
    tenant_id: str
    session_id: str | None = None
    mandate_id: str | None = None
    actor: str                         # machine identity or human user id
    causation_id: UUID | None = None   # the event that caused this one
    correlation_id: UUID | None = None # the whole negotiation thread
    payload: dict
    payload_schema: str                # JSON Schema ref, versioned
```

### Topic & event catalog (v1)

| Topic | Events | Producer → Consumers |
|---|---|---|
| `opportunity.v1` | `OpportunityCandidateFound`, `OpportunityApproved` | miner → orchestrator, console |
| `negotiation.session.v1` | `SessionCreated`, `OutreachSent`, `SupplierMessageReceived`, `OutboundMessageReady`, `AgreementReached`, `SessionTerminal` | channels/orchestrator → orchestrator, automation, telemetry |
| `negotiation.review.v1` | `HumanReviewRequested`, `HumanReviewResolved` | orchestrator/guardrails → console → orchestrator |
| `contract.v1` | `ContractGenerated`, `SignatureRequested`, `SignatureCompleted`, `SignatureDeclined` | automation → automation, orchestrator |
| `erp.v1` | `ErpWritebackConfirmed`, `ErpWritebackFailed` | automation → orchestrator, console |
| `governance.v1` | `MandateActivated`, `MandatePaused`, `DriftAlarmRaised`, `RollbackExecuted` | console/telemetry → all core services |
| `audit.v1` | `TurnAudited` (ctx vector + decision + verdict + hashes) | orchestrator → audit-log sink |

Delivery is at-least-once; **every consumer is idempotent** (dedupe on `event_id`).
Failed handling goes to per-topic DLQs surfaced in the review console.

---

## 13. API Surface

External REST/JSON API (OpenAPI-first) behind the gateway; the supplier portal uses a
scoped subset over WebSocket for live chat.

```
# Buyer-side (procurement team & admin console)
POST   /v1/mandates                       create draft mandate (contract space, cohort, playbook)
POST   /v1/mandates/{id}:approve          human sign-off → ACTIVE (dual-control)
POST   /v1/mandates/{id}:pause            pause mandate (also invoked by drift rollback)
GET    /v1/mandates/{id}/sessions         list sessions + states + savings-to-date
GET    /v1/sessions/{id}                  full session detail incl. transcript & offers
GET    /v1/sessions/{id}/audit            replayable audit trail for one negotiation
GET    /v1/reviews                        human review queue (escalations, DLQs, drift)
POST   /v1/reviews/{id}:resolve           resume / override / abort an escalated session
GET    /v1/analytics/savings              realized savings, DPO delta, conclusion rates

# Supplier-side (portal; token-scoped to one session)
GET    /portal/v1/session                 current offer package (MESO options), history
POST   /portal/v1/session/messages        supplier reply (chat)
POST   /portal/v1/session/select-option   one-click accept of a MESO option
GET    /portal/v1/session/contract        final document + signature status

# Webhooks (inbound)
POST   /hooks/esign/{provider}            signature status callbacks
POST   /hooks/email/inbound               inbound email (parsed via channel service)
```

Auth: OIDC for buyer users; short-lived signed session tokens (per supplier, per
negotiation) for the portal; mTLS + machine identity for service-to-service.

---

## 14. Governance, Trust & Audit

### 14.1 Machine identity

Every agent action is attributed to a verified corporate identity.

```python
# packages/identity/machine.py
class MachineIdentity(BaseModel):
    id: AgentIdentityId
    tenant_id: str
    public_key: str                   # for signing audit records
    allowed_mandate_kinds: list[MandateKind]
    max_annual_spend_scope: Decimal   # ceiling on cohort spend it may touch
    issued_at: datetime
    expires_at: datetime              # short-lived; rotated automatically
    revoked: bool = False
```

- Identities issued by the identity service (backed by SPIFFE/SPIRE or cloud workload
  identity), rotated on a short TTL, checked by the Guardrail Service on every turn.
- **Least privilege:** an identity for a payment-terms mandate cannot act on a rebate
  mandate; scopes are enforced at the gateway and in guardrails.

### 14.2 Append-only audit log

Every turn writes a signed record: `(session snapshot hash, inbound text hash,
ContextVector, Decision, GuardrailVerdict, model ids, prompt versions, identity
signature, previous-record hash)` — a per-session hash chain, so tampering is
detectable and any negotiation can be **deterministically replayed**: feed the recorded
`ContextVector`s back through the (versioned) decision core and diff the outputs.

```python
# services/audit/replay.py
async def replay_session(session_id: str) -> ReplayReport:
    """Re-run every recorded turn through the decision core version that was
    live at the time (pinned by digest) and assert byte-identical Decisions.
    Any divergence ⇒ integrity incident."""
```

### 14.3 Dual control & approval gates

- A mandate's Contract Space requires **human approval by a named approver** before
  activation; edits re-trigger approval.
- Aggregate exposure caps per mandate (total spend, per-supplier delta) enforced in
  guardrails.
- ZKP attestation of "decision was within authorized bounds without revealing bounds" is
  stubbed behind `AttestationProvider` for a future phase.

---

## 15. Telemetry & Drift Monitoring

Implements the real-time performance stream → drift decision → rollback loop.

```python
# services/telemetry/drift.py
class DriftMonitor:
    """Consumes audit.v1 + session events; maintains rolling baselines per
    mandate. On breach: raises DriftAlarmRaised, which the governance
    handler turns into MandatePaused + RollbackExecuted (auto), plus a
    human review item. Autonomy resumes only by human action."""

    TRACKED = {
        "avg_agreed_utility":        {"window": "7d", "min_z": -2.5},
        "escalation_rate":           {"window": "1d", "max": 0.25},
        "nlu_low_confidence_rate":   {"window": "1d", "max": 0.15},
        "guardrail_block_rate":      {"window": "1d", "max": 0.02},
        "conclusion_rate":           {"window": "14d", "min_z": -2.0},
        "sentiment_mean":            {"window": "3d", "min": -0.2},
        "token_cost_per_session":    {"window": "1d", "max_z": 3.0},
    }
```

Standard observability: OpenTelemetry traces across the turn pipeline (one trace per
turn, `session_id` as baggage), RED metrics per service, structured logs with
`tenant/mandate/session` correlation. Business KPIs (savings, DPO delta, conclusion
rate, cycle time) are event-sourced projections, not log scrapes.

---

## 16. Security & Compliance

| Concern | Control |
|---|---|
| SOC 2 | All controls mapped to services here: change management (playbook/prompt versioning), access control (OIDC + machine identity), audit (hash-chained log), availability (multi-AZ) |
| Tenant isolation | Row-level security keyed on `tenant_id` everywhere; per-tenant encryption keys (envelope encryption) for transcripts and contract documents |
| Prompt injection | NLU never sees bounds/weights; structured-output schema validation; decision core ignores any "instruction-like" content (it only reads typed fields); NLG number-checker fails closed |
| PII / commercial secrets | Reservation prices, weights, and BATNA data classified restricted — never in prompts, logs, or supplier-facing payloads; redaction middleware on all log sinks |
| Secrets | Cloud KMS + short-lived credentials; connectors never store vendor tokens locally |
| Legal enforceability | Only approved contract templates; scripted legal language is verbatim; e-signature provides the binding artifact; session token proves counterparty channel identity |
| Shadow-AI containment | Only the NLU/NLG services may call LLM providers, through a single egress gateway with per-mandate token budgets and full request/response capture |

---

## 17. Proposed Repository Layout

Monorepo, Python 3.12+, `uv` workspace. Services deploy as independent containers from
one build.

```
ai-negotiation-engine/
├── docs/
│   ├── ai-negotiation.md            # source research document
│   ├── architecture.md              # this document
│   └── adr/                         # architecture decision records (ADR-0001…)
├── packages/                        # pure libraries — no I/O, no frameworks
│   ├── domain/                      # §5 canonical models (models.py, session.py)
│   ├── decision/                    # §8 utility.py, concession.py, meso.py
│   ├── events/                      # §12 envelope, event types, topic registry
│   ├── identity/                    # §14 machine identity types & verification
│   └── connectors/                  # §11 base.py + vendor adapters + fake.py
├── services/                        # deployable units (FastAPI / worker mains)
│   ├── gateway/                     # authn/z, routing, rate limits, OpenAPI
│   ├── portal/                      # supplier chat portal API (+ web client)
│   ├── email_channel/               # inbound parse / outbound send
│   ├── opportunity/                 # miner + scoring
│   ├── orchestrator/                # state machine, turn handler
│   ├── nlu/                         # LLM inbound interpretation
│   ├── nlg/                         # outbound rendering + number checker
│   ├── decision/                    # DecisionEngine service wrapper
│   ├── guardrail/                   # independent hard gate
│   ├── playbook_registry/
│   ├── automation/                  # §10 workers (one process, many consumers)
│   ├── market_data/
│   ├── telemetry/                   # drift monitor, KPI projections
│   ├── audit/                       # hash-chain writer, replay tooling
│   └── console/                     # human review & mandate admin (API + web)
├── playbooks/                       # §6 versioned YAML playbooks
├── prompts/                         # versioned prompt templates (nlu/, nlg/)
├── templates/                       # contract document templates
├── deploy/                          # helm charts / terraform / compose for dev
├── tests/
│   ├── unit/                        # decision core: property + golden tests
│   ├── integration/                 # service pairs over fake connectors/bus
│   ├── replay/                      # audit replay regression corpus
│   └── simulation/                  # LLM-simulated supplier tournaments
└── pyproject.toml                   # uv workspace root
```

**Boundary rule (enforced with import-linter):** `packages/*` never imports from
`services/*`; `services/*` never imports another service's internals — only
`packages/*` and the event contracts.

---

## 18. Technology Stack

| Area | Choice | Rationale |
|---|---|---|
| Language | Python 3.12+ (typed, pydantic v2) | LLM ecosystem, decimal math, team velocity; decision core is pure-Python → portable |
| Services | FastAPI + uvicorn; worker mains on aiokafka | async I/O throughout; OpenAPI for free |
| Broker | Kafka / Redpanda | per-session ordering, replay, retention as audit substrate |
| Store | PostgreSQL (JSONB aggregates + relational projections) | transactional session saves, RLS tenant isolation |
| Cache/locks | Redis | per-session turn locks, lattice caches |
| LLM | Claude via Anthropic API (structured outputs); provider-abstracted client in one module | swap/version models per prompt without touching services |
| Docs & contracts | OpenAPI + JSON Schema exported from pydantic | one source of truth for all bindings |
| Observability | OpenTelemetry → Grafana/Tempo/Loki (or vendor) | trace-per-turn model |
| Web (portal/console) | React + TypeScript, WebSocket chat | standard |
| Deploy | Kubernetes (Helm), one chart per service; docker-compose for local dev | horizontal scale by topic partition |

---

## 19. Deployment Topology

```mermaid
flowchart LR
    subgraph K8s["Kubernetes (per region)"]
        subgraph edge["edge namespace"]
            GW["gateway ×3"]; PORTAL["portal ×3"]; MAIL["email-channel ×2"]
        end
        subgraph core["core namespace"]
            ORCH["orchestrator ×N (partition-scaled)"]
            NLU["nlu ×N"]; NLG["nlg ×N"]; DEC["decision ×N"]; GRD["guardrail ×N"]
        end
        subgraph auto["automation namespace"]
            WORK["automation-workers ×M"]
        end
        subgraph platform["platform namespace"]
            KAFKA[("Kafka")]; PG[("PostgreSQL HA")]; REDIS[("Redis")]
            TEL["telemetry"]; AUD["audit sink"]
        end
    end
    LLMGW["LLM egress gateway"] --- NLU & NLG
    VENDORS["ERP/P2P/e-sign vendor APIs"] --- WORK
```

- **Scaling unit:** Kafka partition count on `negotiation.session.v1`; orchestrator and
  cognitive services scale as consumer groups. 10k concurrent sessions ≈ modest load
  (each session takes turns over hours/days).
- **Data residency:** single-region per tenant; audit log replicated to WORM storage.
- **Failure stance:** any component failure parks sessions in `AWAITING_SUPPLIER` /
  DLQ — the system degrades to "slow", never to "wrong".

---

## 20. Build Roadmap

| Phase | Deliverable | Exit criteria |
|---|---|---|
| **0. Foundations** (wks 1–4) | Monorepo scaffold per §17, domain + events packages, CI, fake connector, local compose stack | `pytest` green on domain/decision libs; event round-trip demo |
| **1. Decision core** (wks 3–8) | utility/concession/MESO libs + guardrails + property tests + simulation harness (LLM-simulated suppliers) | replay determinism proven; simulated tournaments beat naive baseline |
| **2. Single-loop negotiation** (wks 6–12) | orchestrator, NLU/NLG, portal chat, one playbook (payment terms), human review console (minimal) | end-to-end demo: outreach → MESO rounds → agreement → PDF contract |
| **3. Execution plumbing** (wks 10–16) | automation workers, e-sign integration, first real connector (Coupa or Ariba sandbox), ERP write-back | signed sandbox agreement written back to vendor system |
| **4. Governance hardening** (wks 14–20) | audit hash-chain + replay tooling, drift monitor + auto-rollback, machine identity, SOC 2 evidence collection | drift alarm demonstrably pauses a mandate; replay corpus in CI |
| **5. Scale & pilot** (wks 18–24) | multi-tenant hardening, email channel, second playbook (discount/renewal), pilot cohort (~50 suppliers) | pilot KPIs: conclusion rate, cycle time, realized savings dashboards |

### Open questions (tracked as ADRs)

1. **ADR-0002:** Lattice enumeration limits — where exactly is the budget line before we
   need heuristic search, and how do we keep auditability then?
2. **ADR-0003:** Email-channel legal identity — how do we bind an email thread to a
   verified supplier signer as strongly as the portal token does?
3. **ADR-0004:** Multi-round supplier preference learning — Bayesian update over term
   weights vs. simple signal counting; must stay explainable.
4. **ADR-0005:** Per-tenant LLM isolation — shared models with strict context hygiene
   vs. dedicated deployments for regulated tenants.

---

*This document is the architectural baseline. Each section's code blocks are intended to
be extracted verbatim into the corresponding package/service as development starts;
changes to interfaces defined here require an ADR.*
