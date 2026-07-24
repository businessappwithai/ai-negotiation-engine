# AI Negotiation Engine

An Autonomous Commercial Negotiation Engine for tail-spend procurement:
it identifies negotiable opportunities, conducts multi-turn bargaining with
suppliers, and executes agreements — with every commercial decision made by a
deterministic, policy-bounded decision core ("glass box" design), never by an
LLM.

- **Research background:** [`docs/ai-negotiation.md`](docs/ai-negotiation.md)
- **System architecture:** [`docs/architecture.md`](docs/architecture.md)

## Layout

| Path | Contents |
|---|---|
| `packages/` | Pure libraries: domain model, decision core (utility / concession / MESO), events, identity, connectors, LLM client |
| `services/` | Deployable units: orchestrator, NLU/NLG, guardrails, automation workers, audit, telemetry, gateway & portal APIs |
| `playbooks/` | Negotiation Stack: versioned YAML playbooks |
| `prompts/` | Versioned NLU prompts and legally approved NLG templates |
| `templates/` | Contract document templates |
| `tests/` | Unit, integration (end-to-end simulated negotiation), and audit-replay suites |

## Getting started

```bash
uv venv && uv pip install -e ".[dev]"     # or: pip install -e ".[dev]"
pytest                                     # 45 tests incl. an end-to-end negotiation
uvicorn services.gateway.app:app --reload  # buyer-side API
uvicorn services.portal.app:app --port 8001  # supplier portal API
```

The default wiring (`services/app_context.py`) uses in-memory infrastructure
and a scripted LLM, so the whole loop — opportunity → outreach → MESO rounds →
agreement → contract → e-signature → ERP write-back — runs locally with no
external dependencies. Install the `llm` extra and inject
`packages.llm.client.AnthropicLlmClient` to run the NLU against Claude.
