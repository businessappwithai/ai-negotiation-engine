"""Session/mandate persistence contract + in-memory implementation.

Production: PostgreSQL, JSONB aggregates with relational projections and
row-level security on tenant_id (architecture §5). The in-memory repository
keeps the same optimistic-concurrency contract so handlers and tests
exercise the real code path.
"""
from __future__ import annotations

from typing import Protocol

from packages.domain.models import Mandate, Supplier
from packages.domain.session import NegotiationSession, SessionState


class ConcurrencyError(RuntimeError):
    pass


class NotFound(KeyError):
    pass


class Repository(Protocol):
    async def load(self, session_id: str) -> NegotiationSession: ...
    async def save(self, session: NegotiationSession) -> None: ...
    async def list_sessions(self, mandate_id: str | None = None,
                            state: SessionState | None = None) -> list[NegotiationSession]: ...
    async def load_mandate(self, mandate_id: str) -> Mandate: ...
    async def save_mandate(self, mandate: Mandate) -> None: ...
    async def load_supplier(self, supplier_id: str) -> Supplier: ...
    async def save_supplier(self, supplier: Supplier) -> None: ...


class InMemoryRepository:
    def __init__(self) -> None:
        self._sessions: dict[str, NegotiationSession] = {}
        self._mandates: dict[str, Mandate] = {}
        self._suppliers: dict[str, Supplier] = {}

    # -- sessions -------------------------------------------------------------

    async def load(self, session_id: str) -> NegotiationSession:
        try:
            return self._sessions[session_id].model_copy(deep=True)
        except KeyError:
            raise NotFound(f"session {session_id!r}") from None

    async def save(self, session: NegotiationSession) -> None:
        stored = self._sessions.get(session.id)
        if stored is not None and stored.version >= session.version:
            raise ConcurrencyError(
                f"stale write for session {session.id}: "
                f"stored v{stored.version} >= incoming v{session.version}")
        self._sessions[session.id] = session.model_copy(deep=True)

    async def list_sessions(self, mandate_id=None, state=None):
        out = []
        for s in self._sessions.values():
            if mandate_id is not None and s.mandate_id != mandate_id:
                continue
            if state is not None and s.state != state:
                continue
            out.append(s.model_copy(deep=True))
        return sorted(out, key=lambda s: s.id)

    # -- mandates ---------------------------------------------------------------

    async def load_mandate(self, mandate_id: str) -> Mandate:
        try:
            return self._mandates[mandate_id].model_copy(deep=True)
        except KeyError:
            raise NotFound(f"mandate {mandate_id!r}") from None

    async def save_mandate(self, mandate: Mandate) -> None:
        self._mandates[mandate.id] = mandate.model_copy(deep=True)

    async def list_mandates(self) -> list[Mandate]:
        return [m.model_copy(deep=True) for m in self._mandates.values()]

    # -- suppliers ----------------------------------------------------------------

    async def load_supplier(self, supplier_id: str) -> Supplier:
        try:
            return self._suppliers[supplier_id].model_copy(deep=True)
        except KeyError:
            raise NotFound(f"supplier {supplier_id!r}") from None

    async def save_supplier(self, supplier: Supplier) -> None:
        self._suppliers[supplier.id] = supplier.model_copy(deep=True)
