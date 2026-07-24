"""ContractGenerated → e-signature envelope (architecture §10).

Production adapters: DocuSign / Adobe Sign, completing via webhook. The fake
adapter can auto-complete so the full loop is exercisable locally.
"""
from __future__ import annotations

import itertools
from typing import Protocol

from packages.events.bus import EventBus
from packages.events.types import (ContractGenerated, SignatureCompleted,
                                   SignatureRequested)


class ESignAdapter(Protocol):
    async def create_envelope(self, session_id: str, document_uri: str) -> str: ...


class FakeESignAdapter:
    def __init__(self) -> None:
        self._seq = itertools.count(1)
        self.envelopes: list[dict] = []

    async def create_envelope(self, session_id: str, document_uri: str) -> str:
        envelope_id = f"ENV-{next(self._seq):06d}"
        self.envelopes.append({"envelope_id": envelope_id,
                               "session_id": session_id,
                               "document_uri": document_uri})
        return envelope_id


class SignatureRouterWorker:
    def __init__(self, esign: ESignAdapter, bus: EventBus,
                 auto_complete: bool = False) -> None:
        self._esign = esign
        self._bus = bus
        self._auto_complete = auto_complete  # dev/test only; prod uses webhooks

    async def handle(self, event: ContractGenerated) -> None:
        assert event.session_id is not None
        envelope_id = await self._esign.create_envelope(
            event.session_id, event.document_uri)
        await self._bus.publish(SignatureRequested(
            session_id=event.session_id, tenant_id=event.tenant_id,
            envelope_id=envelope_id, document_uri=event.document_uri))
        if self._auto_complete:
            await self._bus.publish(SignatureCompleted(
                session_id=event.session_id, tenant_id=event.tenant_id,
                envelope_id=envelope_id, document_uri=event.document_uri))
