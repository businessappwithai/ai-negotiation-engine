# Autonomous Commercial Negotiation Engine — System Architecture

> **Status:** Draft v0.1 · **Source:** [`ai-negotiation.md`](./ai-negotiation.md) · **Audience:** Engineering
>
> This document translates the product research in `ai-negotiation.md` into a concrete,
> buildable system architecture. It defines the service topology, domain model, core
> algorithms, integration plumbing, and governance controls, and links to the canonical
> source files for each component rather than duplicating their code here.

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

**Canonical types** — `Supplier`, `SupplierContact`, `SpendCategory`, `TermType`,
`TermBound`, `ContractSpace`, `Offer`, `MandateKind`, `MandateStatus`, `Mandate` —
live in [`packages/domain/models.py`](../packages/domain/models.py). `TermBound`
carries the closed `[reservation, target]` range for one negotiable variable
(reservation = walk-away value, utility 0.0; target = ideal outcome, utility 1.0);
`ContractSpace` is the complete pre-approved space of offers the agent may make,
enforced as a hard invariant by the Guardrail Service (§14).

**Session aggregate** — `SessionState`, `Channel`, `MessageDirection`,
`TranscriptMessage`, `NegotiationSession` — live in
[`packages/domain/session.py`](../packages/domain/session.py). `NegotiationSession`
is the aggregate root: persisted after every transition, replayable from the audit
log (§14.2).

These files are the source of truth for field names and types — read them directly
rather than trusting a code sample here; a duplicated copy in this document has
drifted from the implementation before and is exactly the failure mode this section
used to invite.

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

Loaded and validated by [`services/playbook_registry/registry.py`](../services/playbook_registry/registry.py)
(`Playbook`, `ConcessionStrategyCfg`, `MesoCfg`, `EscalationCfg`, `PlaybookRegistry`).
V1 playbooks ship as YAML in `playbooks/`, validated at load time and served
read-only; later phases move this DB-backed with per-tenant overrides.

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

`ContextVector`, `SupplierIntent`, `ExtractedTerm` are defined in
[`services/nlu/contracts.py`](../services/nlu/contracts.py) — the ONLY artifact the LLM
contributes to decision-making, and it carries no authority: the decision core
independently validates every extracted number against the transcript and the contract
space. `NluService` (in [`services/nlu/service.py`](../services/nlu/service.py)) wraps
the LLM provider: it renders a versioned Jinja prompt from the session transcript,
requests a structured completion, and raises `NluParseError` on any schema-validation
failure or LLM error — callers must escalate to a human on that error, never guess.

> **Key security property:** the NLU prompt context deliberately excludes reservation
> values, weights, and bounds. A prompt-injection attack in supplier text can at worst
> corrupt the *interpretation*, which the deterministic core then rejects — it can never
> exfiltrate limits the model was never shown, and never authorize a concession.

### 7.2 NLG Service — outbound rendering

`NlgService` ([`services/nlg/service.py`](../services/nlg/service.py)) renders decisions
into supplier-facing language. V1 runs scripted-only (Jinja templates with legally
approved text); generative paraphrasing is designed to plug in later behind the same
gate. Every render call passes through `assert_terms_match`
([`services/nlg/number_checker.py`](../services/nlg/number_checker.py)): a small
deterministic verifier that extracts every numeral in the candidate text and asserts a
1:1 match to the decision's offer terms. **Any mismatch fails closed** (raises rather
than shipping the text).

---

## 8. The Decision Core

Pure, deterministic, dependency-free library (`packages/decision/`) + a thin service
wrapper. This is the heart of the system and the primary target for unit testing,
property testing, and audit replay.

### 8.1 Multi-objective utility

Implements `U(x⃗) = Σ wᵢ·fᵢ(xᵢ)` with normalized per-term scaling, in
[`packages/decision/utility.py`](../packages/decision/utility.py) (`term_utility`,
`offer_utility`, `is_within_space` — direction-agnostic linear map from
`reservation → 0.0` to `target → 1.0`; hard feasibility also evaluates joint
constraints via [`packages/decision/constraints.py`](../packages/decision/constraints.py),
an AST-walking safe expression evaluator, never `eval`).

### 8.2 Concession scheduling

`ConcessionSchedule` ([`packages/decision/concession.py`](../packages/decision/concession.py))
maps negotiation progress to the utility level the engine demands. `time_decay`
(Boulware-style): hold near target early, concede toward the floor as rounds/deadline
are consumed — `demanded_U(t) = floor + (1 - floor) * (1 - t^e)`, where `t ∈ [0,1]` is
progress, `e = curve_exponent` (`e > 1` ⇒ tough early), `floor = min_acceptable_utility`.

### 8.3 MESO generation

[`packages/decision/meso.py`](../packages/decision/meso.py) (`enumerate_lattice`,
`generate_meso`): given a demanded utility level U*, produces k offers with
`U(x⃗₁) ≈ … ≈ U(x⃗ₖ) ≈ U*` that trade different terms against each other, so the supplier
self-selects along their own preferences. Deterministic (total-ordered sort keys — same
inputs always yield the same MESO, required for audit replay). The lattice enumeration
is exhaustive over the contract space's step-grid — tractable and auditable for
tail-spend-sized spaces — and hard-fails past `MAX_LATTICE_POINTS` rather than silently
switching to a heuristic.

### 8.4 The decision function

`DecisionAction`, `Decision` are defined in
[`services/decision/contracts.py`](../services/decision/contracts.py). `DecisionEngine`
([`services/decision/engine.py`](../services/decision/engine.py)) is deterministic — no
I/O, no clock, no randomness; progress and time are inputs — and is the **only**
component with authority over commercial terms. Order of evaluation: escalation triggers
always win; an acceptance is only ever resolved against offers the engine itself already
made (never against numbers the NLU extracted from supplier text alone); a supplier
counter is scored against the concession schedule; otherwise the engine generates the
next MESO at the demanded utility level, or walks away once rounds are exhausted.

### 8.5 Guardrail Service — defense in depth

Even though the decision core is bounded by construction, a **separate** service
re-validates every outbound decision — `GuardrailService`
([`services/guardrail/service.py`](../services/guardrail/service.py)) — using an
independent re-implementation of feasibility checking (a different code path from
`packages/decision`, sharing only the constraint evaluator) so a single bug cannot both
produce and approve an out-of-bounds offer. Checks: every offer in-space, mandate
active/unexpired, session not terminal, round limit, monotonic concessions (never
retract value already on the table), machine identity valid, and the supplier cohort's
total annual spend within the identity's authorized scope. Any failure blocks and
escalates.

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

Transition legality lives in
[`services/orchestrator/machine.py`](../services/orchestrator/machine.py)
(`LEGAL_TRANSITIONS`, `transition()`) — illegal transitions raise `IllegalTransition`.
The full turn pipeline — verification-gated outreach, NLU → decision → guardrails →
NLG → outbound/agreement/escalation, plus drift-monitor observation — is wired in
[`services/orchestrator/handlers.py`](../services/orchestrator/handlers.py)
(`SessionStarter`, `TurnHandler`, `LifecycleHandler`).

**Concurrency model:** each turn persists its `PROCESSING_REPLY` claim immediately
(before the NLU call), so a concurrent second delivery for the same session fails fast
on the optimistic `version` check or the state guard, rather than racing to the end of
the pipeline; `TurnHandler` also tracks recently-processed event ids per session so a
bus redelivery after a turn has already completed is a no-op. **Not yet built:** a real
per-session distributed lock for the production (multi-replica, Kafka-partitioned)
deployment — today's in-memory bus dispatches synchronously in a single process, so the
above is sufficient there but is not itself the distributed lock this section originally
implied already existed. Sessions are independent, so the fleet is designed to scale
horizontally to the "10,000 concurrent negotiations" requirement by partitioning the bus
on `session_id`.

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

Each worker in [`services/automation/workers/`](../services/automation/workers/) is a
thin, idempotent handler around a connector or adapter call.
`ContractGeneratorWorker` (`contract_generator.py`) is keyed on
`(session_id, agreed_offer_hash)`: a re-delivered `AgreementReached` re-emits the prior
`ContractGenerated` instead of regenerating. `SignatureRouterWorker`
(`signature_router.py`), `ErpWritebackWorker` (`erp_writeback.py`, publishes
`ErpWritebackFailed` on any connector exception rather than raising), and
`SupplierVerifierWorker` (`supplier_verifier.py`) follow the same one-handler-per-event
pattern.

---

## 11. The Infrastructure Layer

### 11.1 Connector Hub (ERP / P2P adapters)

`ProcurementConnector` ([`packages/connectors/base.py`](../packages/connectors/base.py))
is the canonical interface every ERP/P2P adapter implements — `list_suppliers`,
`list_open_contracts`, `get_spend_history`, `update_payment_terms` (write-back, returns
the vendor-side change document id for audit), `attach_contract_document`. Adapters own
auth, rate limiting, retry/backoff, pagination, and vendor⇄canonical translation; the
core never sees a vendor payload. Concrete vendor adapters (Ariba, Coupa, Workday,
S/4HANA) are not yet built; [`packages/connectors/fake.py`](../packages/connectors/fake.py)
is the in-memory implementation backing all current tests and local development.

### 11.2 Market Data Service

Feeds the argumentation layer (index-referenced persuasion) and opportunity scoring —
[`services/market_data/service.py`](../services/market_data/service.py). Caches
commodity/price indexes; exposes point-in-time reads so an argument rendered on date D
is reproducible in audit replay.

### 11.3 Opportunity Miner

[`services/opportunity/miner.py`](../services/opportunity/miner.py) (`OpportunityMiner`)
scores the supplier base for negotiable value — the top of the funnel. V1 scoring is
transparent and rule-based (auditable): weighted combination of normalized annual
spend, DPO gap to target, and renewal proximity, minus a risk-flag penalty. Candidates
above threshold are published as `OpportunityCandidateFound`; below-threshold suppliers
are reported, never contacted.

---

## 12. Event-Driven Backbone

**Broker:** Kafka (or Redpanda). Topics partitioned by `session_id` (ordering per
session) or `tenant_id` (batch/fan-out). All events share an envelope; payloads are the
canonical domain types. Events are the system of record — the audit log and all
projections derive from them.

[`packages/events/types.py`](../packages/events/types.py) defines `BaseEvent`
(`event_id`, `occurred_at`, `tenant_id`, `session_id`, `actor`, `causation_id`, plus an
`event_type` property) and every concrete event as its own typed Pydantic subclass
(`SupplierMessageReceived`, `AgreementReached`, `TurnAudited`, etc.) — not a generic
envelope wrapping an untyped `payload` dict as an earlier draft of this document showed;
the typed-subclass approach is what's actually implemented and gives handlers real field
access instead of a runtime schema lookup.

### Topic & event catalog (v1)

The event *names* below match the real catalog in `packages/events/types.py`; the topic
grouping is the target Kafka layout and hasn't been built yet (delivery today is the
in-memory synchronous bus in `packages/events/bus.py`).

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
POST   /v1/suppliers                      register a supplier (manual onboarding; connectors do this in prod)
GET    /v1/suppliers/{id}                 fetch a registered supplier
POST   /v1/mandates/{id}/scan             score the mandate's supplier cohort for negotiable opportunities
POST   /v1/mandates/{id}/opportunities/{supplier_id}:approve
                                          turn a scanned candidate into a live negotiation session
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

`MachineIdentity`, `InMemoryIdentityService` are defined in
[`packages/identity/machine.py`](../packages/identity/machine.py) — `id`, `tenant_id`,
`allowed_mandate_kinds`, `max_annual_spend_scope` (ceiling on the annual spend of the
supplier cohort it may touch, computed from the mandate's cohort at approval time and
enforced by the Guardrail Service — see §8.5), `issued_at`/`expires_at` (short-lived,
rotated), `revoked`.

- Identities issued by the identity service (backed by SPIFFE/SPIRE or cloud workload
  identity in production; in-memory today), rotated on a short TTL, checked by the
  Guardrail Service on every turn.
- **Least privilege:** an identity for a payment-terms mandate cannot act on a rebate
  mandate; scopes are enforced in guardrails (gateway-level enforcement — e.g. rejecting
  a request whose identity doesn't match the calling service — is not yet built).

### 14.2 Append-only audit log

Every turn writes a signed record: `(session snapshot hash, inbound text hash,
ContextVector, Decision, GuardrailVerdict, model ids, prompt versions, identity
signature, previous-record hash)` — a per-session hash chain, so tampering is
detectable and any negotiation can be **deterministically replayed**: feed the recorded
`ContextVector`s back through the (versioned) decision core and diff the outputs.

`replay_session()` in [`services/audit/replay.py`](../services/audit/replay.py) re-runs
every recorded turn through the decision engine against the recorded mandate/session/
context-vector snapshot and asserts a byte-identical `Decision`. Any divergence is an
integrity incident. (Pinning the decision-core version by digest — so replay uses
exactly the code that was live at the time, not today's HEAD — is a stated goal not yet
implemented; today's replay always uses the current `DecisionEngine`.)

### 14.3 Dual control & approval gates

- A mandate's Contract Space requires **human approval by a named approver** before
  activation; edits re-trigger approval.
- Aggregate exposure caps per mandate (total spend, per-supplier delta) enforced in
  guardrails.
- ZKP attestation of "decision was within authorized bounds without revealing bounds" is
  stubbed behind `AttestationProvider` for a future phase.

---

## 15. Telemetry & Drift Monitoring

Implements the real-time performance stream → drift decision → rollback loop:
`DriftMonitor` + `GovernanceService` in
[`services/telemetry/drift.py`](../services/telemetry/drift.py). On breach:
`DriftAlarmRaised` → the mandate is paused (`MandatePaused`) and a human review item is
raised; autonomy resumes only by human action. `TurnHandler` observes every turn
(escalation/guardrail-block/low-confidence rates, sentiment, agreed utility) and calls
`GovernanceService.evaluate_and_enforce` after each one; session conclusions are
observed the same way off `SessionTerminal`. `DriftMonitor` itself only ever evaluates
the latest recorded value (plus history for the z-scored metrics) — the rate/window
computation for `*_rate` metrics happens in `GovernanceService`, not in `DriftMonitor`.
**Known gap:** `token_cost_per_session` has no wiring — nothing in this codebase tracks
LLM token usage yet, so that threshold never fires.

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
│   ├── events/                      # §12 BaseEvent + typed event classes, bus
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

*This document is the architectural baseline: the target design, the "why" behind it,
and pointers to the canonical source. It intentionally does not duplicate implementation
code — the source files linked throughout are the single source of truth for field
names, types, and logic. Where this document's design and the current implementation
diverge (a phase not yet built, a stubbed check), that's called out inline rather than
silently glossed over. Changes to the design described here still warrant an ADR;
changes to the implementation just require updating the code (and, if the design intent
changed too, this document).*
