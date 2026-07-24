"""Append-only, hash-chained audit log (architecture §14.2).

Every turn writes a record carrying everything needed to deterministically
replay the decision: the mandate, the session snapshot exactly as passed to
the decision engine, the context vector, the progress input, the engine's
decision, the guardrail verdict, and the action finally taken. Records form
a per-session hash chain so tampering is detectable.

Production: WORM storage (e.g. S3 object lock) with per-record signatures
from the agent's machine identity; this in-memory version keeps the same
record shape and chain semantics.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Callable

from pydantic import BaseModel, Field

GENESIS = "0" * 64


class AuditRecord(BaseModel):
    session_id: str
    seq: int
    recorded_at: datetime
    mandate: dict
    session_snapshot: dict          # state exactly as passed to DecisionEngine
    context_vector: dict
    progress: str                   # Decimal as string
    decision: dict                  # raw engine output (pre-guardrail)
    final_action: str               # action after guardrail intervention
    verdict: dict
    prev_hash: str
    record_hash: str = ""
    identity_signature: str = ""    # stub: signed by machine identity in prod

    def compute_hash(self) -> str:
        payload = self.model_dump(mode="json")
        payload.pop("record_hash", None)
        payload.pop("identity_signature", None)
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode()).hexdigest()


class AuditLog:
    def __init__(self, now_fn: Callable[[], datetime] | None = None) -> None:
        self._records: dict[str, list[AuditRecord]] = {}
        self._now = now_fn or (lambda: datetime.now(timezone.utc))

    async def record_turn(
        self,
        *,
        session_id: str,
        mandate: dict,
        session_snapshot: dict,
        context_vector: dict,
        progress: str,
        decision: dict,
        final_action: str,
        verdict: dict,
    ) -> AuditRecord:
        chain = self._records.setdefault(session_id, [])
        record = AuditRecord(
            session_id=session_id,
            seq=len(chain),
            recorded_at=self._now(),
            mandate=mandate,
            session_snapshot=session_snapshot,
            context_vector=context_vector,
            progress=progress,
            decision=decision,
            final_action=final_action,
            verdict=verdict,
            prev_hash=chain[-1].record_hash if chain else GENESIS,
        )
        record.record_hash = record.compute_hash()
        chain.append(record)
        return record

    def records(self, session_id: str) -> list[AuditRecord]:
        return list(self._records.get(session_id, []))

    def verify_chain(self, session_id: str) -> bool:
        prev = GENESIS
        for record in self._records.get(session_id, []):
            if record.prev_hash != prev:
                return False
            if record.compute_hash() != record.record_hash:
                return False
            prev = record.record_hash
        return True
