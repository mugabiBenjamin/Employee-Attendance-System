"""Unit tests for immutable domain value objects."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import date, time
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from app.domain.exceptions import ValidationError
from app.domain.value_objects import (
    AuditContext,
    DateRange,
    Email,
    IdempotencyKey,
    Money,
    PhoneNumber,
    ShiftWindow,
    TenantId,
)


def test_tenant_id_valid_and_invalid() -> None:
    uid = uuid4()
    tid = TenantId(uid)
    assert str(tid) == str(uid)
    assert TenantId.from_str(f"  {uid}  ") == tid
    assert isinstance(TenantId.generate().value, UUID)

    with pytest.raises(ValidationError):
        TenantId.from_str("not-a-uuid")
    with pytest.raises(ValidationError):
        TenantId.from_str("   ")
    with pytest.raises(ValidationError):
        TenantId("raw-str")  # type: ignore[arg-type]


def test_email_normalization_and_validation() -> None:
    email = Email("  Alice.Smith@Example.COM ")
    assert email.value == "alice.smith@example.com"
    assert email.local_part == "alice.smith"
    assert email.domain == "example.com"
    assert str(email) == "alice.smith@example.com"

    with pytest.raises(FrozenInstanceError):
        email.value = "other@example.com"  # type: ignore[misc]

    for bad in ("", "no-at-sign", "a@b", "a b@example.com", "a@" + "x" * 255 + ".com"):
        with pytest.raises(ValidationError):
            Email(bad)


def test_date_range_invariants_and_helpers() -> None:
    r1 = DateRange(date(2026, 5, 1), date(2026, 5, 3))
    assert r1.inclusive_days == 3
    assert r1.contains(date(2026, 5, 2)) is True
    assert r1.contains(date(2026, 5, 4)) is False
    assert list(r1.iter_days()) == [date(2026, 5, 1), date(2026, 5, 2), date(2026, 5, 3)]

    r2 = DateRange(date(2026, 5, 3), date(2026, 5, 5))
    r3 = DateRange(date(2026, 5, 4), date(2026, 5, 6))
    assert r1.overlaps(r2) is True
    assert r1.overlaps(r3) is False

    with pytest.raises(ValidationError):
        DateRange(date(2026, 5, 10), date(2026, 5, 9))


def test_money_arithmetic_and_invariants() -> None:
    m1 = Money(Decimal("100.125"), "usd")
    assert m1.amount == Decimal("100.13")
    assert m1.currency == "USD"
    assert str(m1) == "USD 100.13"

    m2 = Money(Decimal("49.87"), "USD")
    assert m1.add(m2) == Money(Decimal("150.00"), "USD")
    assert m1.subtract(m2) == Money(Decimal("50.26"), "USD")
    assert m2.multiply(2) == Money(Decimal("99.74"), "USD")
    assert Money.zero("eur") == Money(Decimal("0.00"), "EUR")

    with pytest.raises(ValidationError):
        Money(Decimal("-0.01"), "USD")
    with pytest.raises(ValidationError):
        Money(Decimal("10.00"), "US")
    with pytest.raises(ValidationError):
        m1.add(Money(Decimal("1.00"), "EUR"))
    with pytest.raises(ValidationError):
        m2.subtract(m1)
    with pytest.raises(ValidationError):
        m1.multiply(Decimal("-1"))


def test_shift_window_regular_and_overnight() -> None:
    day_shift = ShiftWindow(time(9, 0), time(17, 30), is_overnight=False, break_duration_minutes=30)
    assert day_shift.gross_duration_minutes == 510
    assert day_shift.net_duration_minutes == 480
    assert day_shift.net_duration_hours == Decimal("8.00")

    night_shift = ShiftWindow(time(22, 0), time(6, 0), is_overnight=True, break_duration_minutes=30)
    assert night_shift.gross_duration_minutes == 480
    assert night_shift.net_duration_minutes == 450
    assert night_shift.net_duration_hours == Decimal("7.50")

    with pytest.raises(ValidationError):
        ShiftWindow(time(17, 0), time(9, 0), is_overnight=False)
    with pytest.raises(ValidationError):
        ShiftWindow(time(22, 0), time(22, 0), is_overnight=True)
    with pytest.raises(ValidationError):
        ShiftWindow(time(9, 0), time(10, 0), break_duration_minutes=60)
    with pytest.raises(ValidationError):
        ShiftWindow(time(9, 0), time(17, 0), break_duration_minutes=-5)


def test_phone_number_validation() -> None:
    phone = PhoneNumber(" +1 (415) 555-0199 ")
    assert phone.value == "+1 (415) 555-0199"
    assert phone.digits == "14155550199"
    assert phone.e164 == "+14155550199"

    for bad in ("123", "abc-def-ghij", "+1234567890123456"):
        with pytest.raises(ValidationError):
            PhoneNumber(bad)


def test_idempotency_key_and_audit_context() -> None:
    key = IdempotencyKey("  order:2026-05-01_abc.1  ")
    assert str(key) == "order:2026-05-01_abc.1"

    for bad in ("", "   ", "bad key with spaces", "x" * 129):
        with pytest.raises(ValidationError):
            IdempotencyKey(bad)

    tid = uuid4()
    ctx = AuditContext.from_request(
        tenant_id=tid,
        user_id=7,
        request_id="req-abc-123",
        ip_address="203.0.113.10",
        user_agent="Mozilla/" + "x" * 300,
    )
    assert ctx.tenant_id == tid
    assert ctx.user_agent is not None
    assert len(ctx.user_agent) == 255

    with pytest.raises(ValidationError):
        AuditContext(request_id="r" * 65)
