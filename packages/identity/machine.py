"""Verified machine identities for autonomous agents (architecture §14.1).

Production backing: SPIFFE/SPIRE or cloud workload identity with short-TTL
rotation. The in-memory service keeps the same contract so guardrails and
tests exercise the real verification path.
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable

from pydantic import BaseModel, Field

from packages.domain.models import MandateKind


class IdentityError(Exception):
    """Unknown, expired, revoked, or out-of-scope identity."""


class MachineIdentity(BaseModel):
    id: str
    tenant_id: str
    public_key: str = ""                    # for signing audit records
    allowed_mandate_kinds: list[MandateKind] = Field(default_factory=list)
    max_annual_spend_scope: Decimal = Decimal(0)
    issued_at: datetime
    expires_at: datetime
    revoked: bool = False


class InMemoryIdentityService:
    def __init__(self, now_fn: Callable[[], datetime] | None = None) -> None:
        self._identities: dict[str, MachineIdentity] = {}
        self._now = now_fn or (lambda: datetime.now(timezone.utc))

    def issue(
        self,
        tenant_id: str,
        allowed_mandate_kinds: list[MandateKind],
        max_annual_spend_scope: Decimal,
        ttl: timedelta = timedelta(hours=12),
    ) -> MachineIdentity:
        now = self._now()
        identity = MachineIdentity(
            id=f"mid-{uuid.uuid4().hex[:12]}",
            tenant_id=tenant_id,
            allowed_mandate_kinds=allowed_mandate_kinds,
            max_annual_spend_scope=max_annual_spend_scope,
            issued_at=now,
            expires_at=now + ttl,
        )
        self._identities[identity.id] = identity
        return identity

    def verify(self, identity_id: str, kind: MandateKind | None = None) -> MachineIdentity:
        identity = self._identities.get(identity_id)
        if identity is None:
            raise IdentityError(f"unknown identity {identity_id!r}")
        if identity.revoked:
            raise IdentityError(f"identity {identity_id!r} is revoked")
        if identity.expires_at <= self._now():
            raise IdentityError(f"identity {identity_id!r} has expired")
        if kind is not None and kind not in identity.allowed_mandate_kinds:
            raise IdentityError(
                f"identity {identity_id!r} not scoped for mandate kind {kind.value}")
        return identity

    def revoke(self, identity_id: str) -> None:
        if identity_id in self._identities:
            self._identities[identity_id].revoked = True
