"""Domain exception hierarchy.

Pure Python exceptions independent of HTTP or web frameworks. Presentation
layer handlers translate these into RFC 7807 Problem Details responses.
"""

from __future__ import annotations

from typing import Any, ClassVar


class DomainError(Exception):
    """Base class for all domain-level errors."""

    default_code: ClassVar[str] = "domain_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.message = message
        self.code = code or self.default_code
        self.details: dict[str, Any] = dict(details) if details else {}
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        """Serialize error metadata for structured logging or problem details."""
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.details:
            payload["details"] = self.details
        return payload


class NotFoundError(DomainError):
    """Raised when a requested aggregate or entity cannot be found."""

    default_code: ClassVar[str] = "not_found"

    def __init__(
        self,
        message: str | None = None,
        *,
        resource: str | None = None,
        identifier: Any = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.resource = resource
        self.identifier = identifier
        merged_details = dict(details) if details else {}
        if resource is not None:
            merged_details.setdefault("resource", resource)
        if identifier is not None:
            merged_details.setdefault("identifier", str(identifier))
        resolved_message = message or (
            f"{resource} '{identifier}' was not found"
            if resource is not None and identifier is not None
            else f"{resource} was not found"
            if resource is not None
            else "Requested resource was not found"
        )
        super().__init__(resolved_message, code=code, details=merged_details)


class ConflictError(DomainError):
    """Raised when a state conflict or uniqueness violation occurs."""

    default_code: ClassVar[str] = "conflict"


class ValidationError(DomainError):
    """Raised when a domain invariant or value-object constraint is violated."""

    default_code: ClassVar[str] = "validation_error"

    def __init__(
        self,
        message: str,
        *,
        field: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.field = field
        merged_details = dict(details) if details else {}
        if field is not None:
            merged_details.setdefault("field", field)
        super().__init__(message, code=code, details=merged_details)


class AuthenticationError(DomainError):
    """Raised when identity verification fails (invalid credentials or token)."""

    default_code: ClassVar[str] = "authentication_error"


class AuthorizationError(DomainError):
    """Raised when an authenticated actor lacks permission for an action."""

    default_code: ClassVar[str] = "authorization_error"

    def __init__(
        self,
        message: str = "Insufficient permissions to perform this action",
        *,
        required_permission: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.required_permission = required_permission
        merged_details = dict(details) if details else {}
        if required_permission is not None:
            merged_details.setdefault("required_permission", required_permission)
        super().__init__(message, code=code, details=merged_details)


class BusinessRuleViolationError(DomainError):
    """Raised when a valid input violates a domain business rule."""

    default_code: ClassVar[str] = "business_rule_violation"


class OptimisticLockError(ConflictError):
    """Raised when an optimistic concurrency version check fails."""

    default_code: ClassVar[str] = "optimistic_lock_conflict"

    def __init__(
        self,
        message: str = "Resource was modified by another request; please retry",
        *,
        expected_version: int | None = None,
        actual_version: int | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.expected_version = expected_version
        self.actual_version = actual_version
        merged_details = dict(details) if details else {}
        if expected_version is not None:
            merged_details.setdefault("expected_version", expected_version)
        if actual_version is not None:
            merged_details.setdefault("actual_version", actual_version)
        super().__init__(message, code=code, details=merged_details)


class RateLimitExceededError(DomainError):
    """Raised when a tenant, user, or endpoint exceeds its rate-limit budget."""

    default_code: ClassVar[str] = "rate_limit_exceeded"

    def __init__(
        self,
        message: str = "Rate limit exceeded; please retry later",
        *,
        retry_after_seconds: int = 60,
        limit: int | None = None,
        remaining: int = 0,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        self.limit = limit
        self.remaining = max(0, int(remaining))
        merged_details = dict(details) if details else {}
        merged_details.setdefault("retry_after_seconds", self.retry_after_seconds)
        if limit is not None:
            merged_details.setdefault("limit", limit)
        merged_details.setdefault("remaining", self.remaining)
        super().__init__(message, code=code, details=merged_details)


class IdempotencyConflictError(ConflictError):
    """Raised when an Idempotency-Key is reused with a different payload or in-flight request."""

    default_code: ClassVar[str] = "idempotency_conflict"

    def __init__(
        self,
        message: str = "Idempotency key conflict: request already in progress or payload differs",
        *,
        idempotency_key: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.idempotency_key = idempotency_key
        merged_details = dict(details) if details else {}
        if idempotency_key is not None:
            merged_details.setdefault("idempotency_key", idempotency_key)
        super().__init__(message, code=code, details=merged_details)


class ExternalServiceError(DomainError):
    """Raised when an external dependency (SMTP, webhook, remote service) fails."""

    default_code: ClassVar[str] = "external_service_error"

    def __init__(
        self,
        message: str = "External service unavailable",
        *,
        service_name: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.service_name = service_name
        merged_details = dict(details) if details else {}
        if service_name is not None:
            merged_details.setdefault("service_name", service_name)
        super().__init__(message, code=code, details=merged_details)
