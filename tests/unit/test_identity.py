from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from packages.domain.models import MandateKind
from packages.identity.machine import IdentityError, InMemoryIdentityService

FIXED_NOW = datetime(2026, 7, 24, 12, 0, tzinfo=timezone.utc)


def now_fn():
    return FIXED_NOW


def test_issue_returns_verifiable_identity():
    svc = InMemoryIdentityService(now_fn=now_fn)
    identity = svc.issue("tenant-1", [MandateKind.PAYMENT_TERMS], Decimal(100_000))
    verified = svc.verify(identity.id, MandateKind.PAYMENT_TERMS)
    assert verified.id == identity.id
    assert verified.max_annual_spend_scope == Decimal(100_000)


def test_verify_unknown_identity_raises():
    svc = InMemoryIdentityService(now_fn=now_fn)
    with pytest.raises(IdentityError):
        svc.verify("mid-does-not-exist")


def test_verify_wrong_mandate_kind_raises():
    svc = InMemoryIdentityService(now_fn=now_fn)
    identity = svc.issue("tenant-1", [MandateKind.PAYMENT_TERMS], Decimal(0))
    with pytest.raises(IdentityError):
        svc.verify(identity.id, MandateKind.REBATE)


def test_verify_expired_identity_raises():
    svc = InMemoryIdentityService(now_fn=now_fn)
    identity = svc.issue("tenant-1", [MandateKind.PAYMENT_TERMS], Decimal(0),
                         ttl=timedelta(hours=1))
    later = InMemoryIdentityService(now_fn=lambda: FIXED_NOW + timedelta(hours=2))
    later._identities[identity.id] = identity
    with pytest.raises(IdentityError):
        later.verify(identity.id, MandateKind.PAYMENT_TERMS)


def test_revoke_blocks_future_verification():
    svc = InMemoryIdentityService(now_fn=now_fn)
    identity = svc.issue("tenant-1", [MandateKind.PAYMENT_TERMS], Decimal(0))
    svc.revoke(identity.id)
    with pytest.raises(IdentityError):
        svc.verify(identity.id, MandateKind.PAYMENT_TERMS)


def test_revoke_unknown_identity_is_a_noop():
    svc = InMemoryIdentityService(now_fn=now_fn)
    svc.revoke("mid-does-not-exist")  # must not raise
