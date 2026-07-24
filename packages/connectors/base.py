"""Canonical connector interface every ERP/P2P adapter implements (architecture §11.1).

Adapters own: auth (via the secrets service), rate limiting, retry/backoff,
pagination, and translation vendor <-> canonical. The core speaks only these
types.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from decimal import Decimal

from pydantic import BaseModel

from packages.domain.models import Supplier


class OpenContractRecord(BaseModel):
    supplier_id: str
    contract_ref: str
    description: str = ""
    annual_value: Decimal = Decimal(0)
    renewal_date: date | None = None


class SpendRecord(BaseModel):
    supplier_id: str
    month: date
    amount: Decimal


class ProcurementConnector(ABC):
    vendor: str  # "ariba" | "coupa" | "workday" | "s4hana" | "fake"

    @abstractmethod
    async def list_suppliers(
        self, tenant_id: str, cursor: str | None = None
    ) -> tuple[list[Supplier], str | None]: ...

    @abstractmethod
    async def list_open_contracts(
        self, tenant_id: str, supplier_ids: list[str]
    ) -> list[OpenContractRecord]: ...

    @abstractmethod
    async def get_spend_history(
        self, tenant_id: str, supplier_id: str, months: int
    ) -> list[SpendRecord]: ...

    @abstractmethod
    async def update_payment_terms(
        self, tenant_id: str, supplier_id: str, new_terms_days: int, contract_ref: str
    ) -> str:
        """Write-back. Returns the vendor-side change document id (for audit)."""

    @abstractmethod
    async def attach_contract_document(
        self, tenant_id: str, contract_ref: str, document_uri: str
    ) -> str: ...
