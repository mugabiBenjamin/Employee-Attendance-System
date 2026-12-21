"""Unit tests for the domain exception hierarchy."""

from __future__ import annotations

from app.domain.exceptions import (
    AuthenticationError,
    AuthorizationError,
    BusinessRuleViolationError,
    ConflictError,
    DomainError,
    ExternalServiceError,
    IdempotencyConflictError,
    NotFoundError,
    OptimisticLockError,
    RateLimitExceededError,
    ValidationError,
)


def test_domain_error_serialization() -> None:
    err = DomainError("something failed", details={"key": "val"})
    assert err.code == "domain_error"
    assert err.message == "something failed"
    assert str(err) == "something failed"
    assert err.to_dict() == {
        "code": "domain_error",
        "message": "something failed",
        "details": {"key": "val"},
    }

    minimal = DomainError("minimal")
    assert minimal.to_dict() == {"code": "domain_error", "message": "minimal"}


def test_not_found_error_message_formatting() -> None:
    err = NotFoundError(resource="User", identifier=42)
    assert err.code == "not_found"
    assert err.message == "User '42' was not found"
    assert err.details == {"resource": "User", "identifier": "42"}

    err_no_id = NotFoundError(resource="ShiftPattern")
    assert err_no_id.message == "ShiftPattern was not found"

    err_custom = NotFoundError("Custom missing message", resource="Role", identifier=7)
    assert err_custom.message == "Custom missing message"


def test_validation_and_authorization_errors() -> None:
    val = ValidationError("Invalid email", field="email")
    assert isinstance(val, DomainError)
    assert val.code == "validation_error"
    assert val.field == "email"
    assert val.details["field"] == "email"

    authz = AuthorizationError("Denied", required_permission="manage_roles")
    assert authz.code == "authorization_error"
    assert authz.required_permission == "manage_roles"
    assert authz.details["required_permission"] == "manage_roles"

    authn = AuthenticationError("Invalid credentials")
    assert authn.code == "authentication_error"

    rule = BusinessRuleViolationError("Insufficient leave balance")
    assert rule.code == "business_rule_violation"


def test_conflict_subclasses() -> None:
    lock = OptimisticLockError(expected_version=2, actual_version=3)
    assert isinstance(lock, ConflictError)
    assert isinstance(lock, DomainError)
    assert lock.code == "optimistic_lock_conflict"
    assert lock.details == {"expected_version": 2, "actual_version": 3}

    idem = IdempotencyConflictError(idempotency_key="req-123")
    assert isinstance(idem, ConflictError)
    assert idem.code == "idempotency_conflict"
    assert idem.details["idempotency_key"] == "req-123"


def test_rate_limit_and_external_service_errors() -> None:
    rate = RateLimitExceededError(retry_after_seconds=0, limit=100, remaining=-5)
    assert rate.code == "rate_limit_exceeded"
    assert rate.retry_after_seconds == 1
    assert rate.remaining == 0
    assert rate.limit == 100
    assert rate.details["retry_after_seconds"] == 1

    ext = ExternalServiceError("SMTP timed out", service_name="smtp")
    assert ext.code == "external_service_error"
    assert ext.service_name == "smtp"
    assert ext.details["service_name"] == "smtp"
