"""Core immutable domain value objects.

All value objects enforce their invariants at construction time and raise
:class:`~app.domain.exceptions.ValidationError` on invalid input.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, time, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import UUID, uuid4

from app.domain.exceptions import ValidationError

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_ALLOWED_PATTERN = re.compile(r"^\+?[0-9][0-9\s\-\(\)]{6,24}$")
_CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")
_IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_\-:.]{1,128}$")
_TWO_DP = Decimal("0.01")
_MINUTES_PER_DAY = 24 * 60


@dataclass(frozen=True, slots=True)
class TenantId:
    """Strongly-typed multi-tenant identifier wrapping a UUID."""

    value: UUID

    def __post_init__(self) -> None:
        if not isinstance(self.value, UUID):
            raise ValidationError("TenantId must wrap a valid UUID", field="tenant_id")

    @classmethod
    def from_str(cls, raw: str) -> TenantId:
        """Parse a UUID string into a :class:`TenantId`."""
        if not isinstance(raw, str) or not raw.strip():
            raise ValidationError("Tenant ID string cannot be empty", field="tenant_id")
        try:
            return cls(UUID(raw.strip()))
        except ValueError as exc:
            raise ValidationError(
                f"Invalid tenant UUID: {raw!r}",
                field="tenant_id",
            ) from exc

    @classmethod
    def generate(cls) -> TenantId:
        """Generate a new random v4 :class:`TenantId`."""
        return cls(uuid4())

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True, slots=True)
class Email:
    """Normalized, validated email address (lowercase, stripped)."""

    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.value, str):
            raise ValidationError("Email must be a string", field="email")
        normalized = self.value.strip().lower()
        if not normalized or len(normalized) > 255 or not _EMAIL_PATTERN.match(normalized):
            raise ValidationError(f"Invalid email address: {self.value!r}", field="email")
        object.__setattr__(self, "value", normalized)

    @property
    def local_part(self) -> str:
        """Return the portion before '@'."""
        return self.value.split("@", 1)[0]

    @property
    def domain(self) -> str:
        """Return the domain portion after '@'."""
        return self.value.split("@", 1)[1]

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class DateRange:
    """Closed calendar date interval ``[start_date, end_date]``."""

    start_date: date
    end_date: date

    def __post_init__(self) -> None:
        if not isinstance(self.start_date, date) or not isinstance(self.end_date, date):
            raise ValidationError("start_date and end_date must be date instances")
        if self.end_date < self.start_date:
            raise ValidationError(
                "end_date must be greater than or equal to start_date",
                field="end_date",
            )

    @property
    def inclusive_days(self) -> int:
        """Return the number of calendar days covered, inclusive of both endpoints."""
        return (self.end_date - self.start_date).days + 1

    def contains(self, day: date) -> bool:
        """Return True if ``day`` falls within ``[start_date, end_date]``."""
        return self.start_date <= day <= self.end_date

    def overlaps(self, other: DateRange) -> bool:
        """Return True if two inclusive date ranges share at least one day."""
        return self.start_date <= other.end_date and other.start_date <= self.end_date

    def iter_days(self) -> Iterator[date]:
        """Yield each date from ``start_date`` through ``end_date`` inclusive."""
        current = self.start_date
        while current <= self.end_date:
            yield current
            current += timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Money:
    """Non-negative monetary amount quantized to 2 decimal places with ISO-4217 currency."""

    amount: Decimal
    currency: str = "USD"

    def __post_init__(self) -> None:
        if isinstance(self.amount, bool) or not isinstance(self.amount, (Decimal, int, str)):
            raise ValidationError(
                "Money amount must be a Decimal, int, or numeric string", field="amount"
            )
        try:
            dec = self.amount if isinstance(self.amount, Decimal) else Decimal(str(self.amount))
        except (InvalidOperation, ValueError) as exc:
            raise ValidationError(
                f"Invalid monetary amount: {self.amount!r}", field="amount"
            ) from exc
        if not dec.is_finite():
            raise ValidationError("Money amount must be finite", field="amount")
        if dec < Decimal("0"):
            raise ValidationError("Money amount cannot be negative", field="amount")
        quantized = dec.quantize(_TWO_DP, rounding=ROUND_HALF_UP)

        if not isinstance(self.currency, str):
            raise ValidationError("Currency must be a 3-letter ISO code", field="currency")
        norm_currency = self.currency.strip().upper()
        if not _CURRENCY_PATTERN.match(norm_currency):
            raise ValidationError(
                f"Invalid ISO-4217 currency code: {self.currency!r}", field="currency"
            )

        object.__setattr__(self, "amount", quantized)
        object.__setattr__(self, "currency", norm_currency)

    @classmethod
    def zero(cls, currency: str = "USD") -> Money:
        """Return a zero-value :class:`Money` instance."""
        return cls(Decimal("0.00"), currency)

    def _assert_same_currency(self, other: Money) -> None:
        if self.currency != other.currency:
            raise ValidationError(
                f"Currency mismatch: cannot combine {self.currency} and {other.currency}",
                field="currency",
            )

    def add(self, other: Money) -> Money:
        """Return the sum of two same-currency amounts."""
        self._assert_same_currency(other)
        return Money(self.amount + other.amount, self.currency)

    def subtract(self, other: Money) -> Money:
        """Return the non-negative difference between two same-currency amounts."""
        self._assert_same_currency(other)
        result = self.amount - other.amount
        if result < Decimal("0"):
            raise ValidationError("Subtraction would result in negative Money", field="amount")
        return Money(result, self.currency)

    def multiply(self, factor: Decimal | int) -> Money:
        """Scale monetary amount by a non-negative factor."""
        if isinstance(factor, bool) or not isinstance(factor, (Decimal, int)):
            raise ValidationError("Multiplier must be a Decimal or int", field="factor")
        dec_factor = Decimal(factor) if isinstance(factor, int) else factor
        if not dec_factor.is_finite() or dec_factor < Decimal("0"):
            raise ValidationError("Multiplier must be finite and non-negative", field="factor")
        return Money(self.amount * dec_factor, self.currency)

    def __str__(self) -> str:
        return f"{self.currency} {self.amount:.2f}"


@dataclass(frozen=True, slots=True)
class ShiftWindow:
    """Validated shift time window supporting regular and overnight shifts."""

    start_time: time
    end_time: time
    is_overnight: bool = False
    break_duration_minutes: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.start_time, time) or not isinstance(self.end_time, time):
            raise ValidationError("start_time and end_time must be time instances")
        if isinstance(self.break_duration_minutes, bool) or not isinstance(
            self.break_duration_minutes, int
        ):
            raise ValidationError(
                "break_duration_minutes must be an integer", field="break_duration_minutes"
            )
        if self.break_duration_minutes < 0:
            raise ValidationError(
                "break_duration_minutes cannot be negative", field="break_duration_minutes"
            )

        if self.is_overnight:
            if self.start_time == self.end_time:
                raise ValidationError(
                    "Overnight shift start_time and end_time cannot be identical",
                    field="end_time",
                )
        else:
            if self.start_time >= self.end_time:
                raise ValidationError(
                    "Non-overnight shift start_time must be earlier than end_time",
                    field="end_time",
                )

        if self.break_duration_minutes >= self.gross_duration_minutes:
            raise ValidationError(
                "break_duration_minutes must be shorter than total shift duration",
                field="break_duration_minutes",
            )

    @property
    def gross_duration_minutes(self) -> int:
        """Total shift length in minutes before subtracting break duration."""
        start_mins = self.start_time.hour * 60 + self.start_time.minute
        end_mins = self.end_time.hour * 60 + self.end_time.minute
        if self.is_overnight and end_mins <= start_mins:
            return (_MINUTES_PER_DAY - start_mins) + end_mins
        return end_mins - start_mins

    @property
    def net_duration_minutes(self) -> int:
        """Scheduled working minutes after subtracting break duration."""
        return self.gross_duration_minutes - self.break_duration_minutes

    @property
    def net_duration_hours(self) -> Decimal:
        """Scheduled working hours quantized to 2 decimal places."""
        return (Decimal(self.net_duration_minutes) / Decimal(60)).quantize(
            _TWO_DP,
            rounding=ROUND_HALF_UP,
        )


@dataclass(frozen=True, slots=True)
class PhoneNumber:
    """Validated international / E.164-compatible phone number."""

    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.value, str):
            raise ValidationError("Phone number must be a string", field="phone")
        normalized = self.value.strip()
        if not _PHONE_ALLOWED_PATTERN.match(normalized):
            raise ValidationError(f"Invalid phone number format: {self.value!r}", field="phone")
        digit_count = sum(ch.isdigit() for ch in normalized)
        if digit_count < 7 or digit_count > 15:
            raise ValidationError(
                "Phone number must contain between 7 and 15 digits",
                field="phone",
            )
        object.__setattr__(self, "value", normalized)

    @property
    def digits(self) -> str:
        """Return only the numeric digits of the phone number."""
        return "".join(ch for ch in self.value if ch.isdigit())

    @property
    def e164(self) -> str:
        """Return compact E.164-style representation preserving leading '+' if present."""
        prefix = "+" if self.value.startswith("+") else ""
        return f"{prefix}{self.digits}"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class IdempotencyKey:
    """Validated HTTP Idempotency-Key value for safe mutating request retries."""

    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.value, str):
            raise ValidationError("Idempotency key must be a string", field="idempotency_key")
        normalized = self.value.strip()
        if not _IDEMPOTENCY_KEY_PATTERN.match(normalized):
            raise ValidationError(
                "Idempotency key must be 1-128 characters using [A-Za-z0-9_-:.]",
                field="idempotency_key",
            )
        object.__setattr__(self, "value", normalized)

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class AuditContext:
    """Request-scoped correlation metadata attached to audit logs and mutations."""

    tenant_id: UUID | None = None
    user_id: int | None = None
    request_id: str | None = None
    ip_address: str | None = None
    user_agent: str | None = None

    def __post_init__(self) -> None:
        if self.tenant_id is not None and not isinstance(self.tenant_id, UUID):
            raise ValidationError("AuditContext.tenant_id must be a UUID", field="tenant_id")
        if self.request_id is not None:
            stripped_req = self.request_id.strip()
            if len(stripped_req) > 64:
                raise ValidationError("request_id cannot exceed 64 characters", field="request_id")
            object.__setattr__(self, "request_id", stripped_req or None)
        if self.ip_address is not None:
            stripped_ip = self.ip_address.strip()
            if len(stripped_ip) > 64:
                raise ValidationError("ip_address cannot exceed 64 characters", field="ip_address")
            object.__setattr__(self, "ip_address", stripped_ip or None)
        if self.user_agent is not None:
            stripped_ua = self.user_agent.strip()
            if len(stripped_ua) > 255:
                raise ValidationError("user_agent cannot exceed 255 characters", field="user_agent")
            object.__setattr__(self, "user_agent", stripped_ua or None)

    @classmethod
    def from_request(
        cls,
        *,
        tenant_id: UUID | None = None,
        user_id: int | None = None,
        request_id: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> AuditContext:
        """Create an :class:`AuditContext`, safely truncating long User-Agent headers."""
        truncated_ua = (
            user_agent.strip()[:255] if isinstance(user_agent, str) and user_agent.strip() else None
        )
        return cls(
            tenant_id=tenant_id,
            user_id=user_id,
            request_id=request_id,
            ip_address=ip_address,
            user_agent=truncated_ua,
        )
