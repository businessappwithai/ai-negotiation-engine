"""In-memory connector — backs all engine tests and local development."""
from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal

from packages.domain.models import Supplier

from .base import OpenContractRecord, ProcurementConnector, SpendRecord


class FakeProcurementConnector(ProcurementConnector):
    vendor = "fake"

    def __init__(
        self,
        suppliers: list[Supplier] | None = None,
        contracts: list[OpenContractRecord] | None = None,
    ) -> None:
        self.suppliers = {s.id: s for s in (suppliers or [])}
        self.contracts = list(contracts or [])
        self.payment_term_updates: list[dict] = []
        self.attached_documents: list[dict] = []
        self._change_seq = itertools.count(1)

    async def list_suppliers(self, tenant_id, cursor=None):
        return [s for s in self.suppliers.values() if s.tenant_id == tenant_id], None

    async def list_open_contracts(self, tenant_id, supplier_ids):
        return [c for c in self.contracts if c.supplier_id in supplier_ids]

    async def get_spend_history(self, tenant_id, supplier_id, months):
        supplier = self.suppliers.get(supplier_id)
        monthly = (supplier.annual_spend / 12) if supplier else Decimal(0)
        return [
            SpendRecord(supplier_id=supplier_id, month=date(2026, m, 1), amount=monthly)
            for m in range(1, min(months, 12) + 1)
        ]

    async def update_payment_terms(self, tenant_id, supplier_id, new_terms_days, contract_ref):
        change_id = f"CHG-{next(self._change_seq):06d}"
        self.payment_term_updates.append({
            "tenant_id": tenant_id,
            "supplier_id": supplier_id,
            "new_terms_days": new_terms_days,
            "contract_ref": contract_ref,
            "change_document_id": change_id,
        })
        if supplier_id in self.suppliers:
            self.suppliers[supplier_id].current_payment_terms_days = new_terms_days
        return change_id

    async def attach_contract_document(self, tenant_id, contract_ref, document_uri):
        ref = f"DOC-{next(self._change_seq):06d}"
        self.attached_documents.append({
            "tenant_id": tenant_id,
            "contract_ref": contract_ref,
            "document_uri": document_uri,
            "attachment_ref": ref,
        })
        return ref
