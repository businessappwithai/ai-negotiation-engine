"""SessionCreated → supplier contact/KYC verification (architecture §10)."""
from __future__ import annotations

from packages.events.bus import EventBus
from packages.events.types import (SessionCreated, SupplierVerificationFailed,
                                   SupplierVerified)
from services.orchestrator.repository import Repository


class SupplierVerifierWorker:
    def __init__(self, repo: Repository, bus: EventBus) -> None:
        self._repo = repo
        self._bus = bus

    async def handle(self, event: SessionCreated) -> None:
        supplier = await self._repo.load_supplier(event.supplier_id)
        if supplier.risk_flags:
            await self._bus.publish(SupplierVerificationFailed(
                session_id=event.session_id, tenant_id=event.tenant_id,
                supplier_id=supplier.id,
                reason="risk flags: " + ", ".join(supplier.risk_flags)))
            return
        if not any(c.verified for c in supplier.contacts):
            await self._bus.publish(SupplierVerificationFailed(
                session_id=event.session_id, tenant_id=event.tenant_id,
                supplier_id=supplier.id, reason="no verified contact"))
            return
        await self._bus.publish(SupplierVerified(
            session_id=event.session_id, tenant_id=event.tenant_id,
            supplier_id=supplier.id))
