"""Deterministic audit replay (architecture §14.2).

Re-runs every recorded turn through the decision core and asserts identical
Decisions. Any divergence is an integrity incident (tampering, or a
non-deterministic code path that must be fixed).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from packages.domain.models import Mandate
from packages.domain.session import NegotiationSession
from services.audit.log import AuditLog
from services.decision.engine import DecisionEngine
from services.nlu.contracts import ContextVector
from services.playbook_registry.registry import PlaybookRegistry


@dataclass
class ReplayDivergence:
    seq: int
    expected: dict
    actual: dict


@dataclass
class ReplayReport:
    session_id: str
    turns: int = 0
    chain_valid: bool = True
    divergences: list[ReplayDivergence] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.chain_valid and not self.divergences


def replay_session(
    session_id: str,
    audit_log: AuditLog,
    playbooks: PlaybookRegistry,
    engine: DecisionEngine | None = None,
) -> ReplayReport:
    engine = engine or DecisionEngine()
    report = ReplayReport(session_id=session_id,
                          chain_valid=audit_log.verify_chain(session_id))
    for record in audit_log.records(session_id):
        report.turns += 1
        mandate = Mandate.model_validate(record.mandate)
        session = NegotiationSession.model_validate(record.session_snapshot)
        ctx = ContextVector.model_validate(record.context_vector)
        playbook = playbooks.get(mandate.playbook_id)
        decision = engine.decide(mandate, playbook, session, ctx,
                                 progress=Decimal(record.progress))
        actual = decision.model_dump(mode="json")
        if actual != record.decision:
            report.divergences.append(ReplayDivergence(
                seq=record.seq, expected=record.decision, actual=actual))
    return report
