"""Shared Pydantic input-validation primitives for HTTP request schemas.

Request schemas reuse the domain sanitizers through ``AfterValidator`` so the
OpenAPI contract (plain strings with existing length constraints) stays stable
while malformed input is rejected before it reaches application services.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationInfo

from app.domain.exceptions import ValidationError
from app.domain.sanitization import (
    sanitize_http_url,
    sanitize_optional_http_url,
    sanitize_optional_text,
    sanitize_required_text,
    sanitize_tenant_slug,
    sanitize_timezone,
)
from app.domain.value_objects import PhoneNumber


class StrictSchema(BaseModel):
    """Reject unknown fields to prevent mass-assignment at the API boundary."""

    model_config = ConfigDict(extra="forbid")


def _field_name(info: ValidationInfo) -> str:
    return info.field_name or "value"


def _required_single_line(value: str, info: ValidationInfo) -> str:
    field = _field_name(info)
    try:
        return sanitize_required_text(value, field=field)
    except ValidationError as exc:
        raise ValueError(exc.message) from exc


def _optional_single_line(value: str | None, info: ValidationInfo) -> str | None:
    if value is None:
        return None
    field = _field_name(info)
    try:
        return sanitize_optional_text(value, field=field)
    except ValidationError as exc:
        raise ValueError(exc.message) from exc


def _required_multiline(value: str, info: ValidationInfo) -> str:
    field = _field_name(info)
    try:
        return sanitize_required_text(value, field=field, multiline=True)
    except ValidationError as exc:
        raise ValueError(exc.message) from exc


def _optional_multiline(value: str | None, info: ValidationInfo) -> str | None:
    if value is None:
        return None
    field = _field_name(info)
    try:
        return sanitize_optional_text(value, field=field, multiline=True)
    except ValidationError as exc:
        raise ValueError(exc.message) from exc


def _required_http_url(value: str, info: ValidationInfo) -> str:
    field = _field_name(info)
    try:
        return sanitize_http_url(value, field=field)
    except ValidationError as exc:
        raise ValueError(exc.message) from exc


def _optional_http_url(value: str | None, info: ValidationInfo) -> str | None:
    field = _field_name(info)
    try:
        return sanitize_optional_http_url(value, field=field)
    except ValidationError as exc:
        raise ValueError(exc.message) from exc


def _required_phone(value: str, info: ValidationInfo) -> str:
    try:
        return PhoneNumber(value).value
    except ValidationError as exc:
        raise ValueError(exc.message) from exc


def _optional_phone(value: str | None, info: ValidationInfo) -> str | None:
    if value is None:
        return None
    return _required_phone(value, info)


def _timezone(value: str, info: ValidationInfo) -> str:
    field = _field_name(info)
    try:
        return sanitize_timezone(value, field=field)
    except ValidationError as exc:
        raise ValueError(exc.message) from exc


def _tenant_slug(value: str, info: ValidationInfo) -> str:
    field = _field_name(info)
    try:
        return sanitize_tenant_slug(value, field=field)
    except ValidationError as exc:
        raise ValueError(exc.message) from exc


PlainText = Annotated[str, AfterValidator(_required_single_line)]
OptionalPlainText = Annotated[str | None, AfterValidator(_optional_single_line)]
MultilineText = Annotated[str, AfterValidator(_required_multiline)]
OptionalMultilineText = Annotated[str | None, AfterValidator(_optional_multiline)]
HttpUrlText = Annotated[str, AfterValidator(_required_http_url)]
OptionalHttpUrlText = Annotated[str | None, AfterValidator(_optional_http_url)]
PhoneText = Annotated[str, AfterValidator(_required_phone)]
OptionalPhoneText = Annotated[str | None, AfterValidator(_optional_phone)]
TimezoneText = Annotated[str, AfterValidator(_timezone)]
TenantSlugText = Annotated[str, AfterValidator(_tenant_slug)]

__all__ = [
    "HttpUrlText",
    "MultilineText",
    "OptionalHttpUrlText",
    "OptionalMultilineText",
    "OptionalPhoneText",
    "OptionalPlainText",
    "PhoneText",
    "PlainText",
    "StrictSchema",
    "TenantSlugText",
    "TimezoneText",
]
