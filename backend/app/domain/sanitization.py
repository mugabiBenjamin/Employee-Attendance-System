"""Framework-agnostic input normalization and contextual output encoding helpers.

This module centralizes input hygiene for the domain and application layers:

* plain-text fields are NFC-normalized, trimmed, length-checked, and rejected
  when they contain control or invisible formatting characters;
* optional URLs are restricted to absolute ``http``/``https`` URLs without
  embedded credentials;
* header values are scrubbed so CR/LF injection cannot reach logs or mail;
* IANA timezone names are validated at the boundary;
* spreadsheet formula prefixes are neutralized for CSV exports.
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.domain.exceptions import ValidationError

_CONTROL_CATEGORIES = frozenset({"Cc", "Cf", "Cs"})
_MULTILINE_ALLOWED = frozenset({"\n", "\t"})
_ALLOWED_URL_SCHEMES = frozenset({"http", "https"})
_TENANT_SLUG_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CSV_FORMULA_PREFIXES = frozenset({"=", "+", "-", "@"})


def _reject_unsafe_characters(value: str, *, field: str, multiline: bool) -> None:
    for char in value:
        if multiline and char in _MULTILINE_ALLOWED:
            continue
        if unicodedata.category(char) in _CONTROL_CATEGORIES:
            raise ValidationError(
                f"{field} contains disallowed control characters",
                field=field,
            )


def _normalize_plain_text(
    value: str,
    *,
    field: str,
    max_length: int | None,
    multiline: bool,
) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be a string", field=field)
    normalized = unicodedata.normalize("NFC", value)
    if multiline:
        normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    normalized = normalized.strip()
    _reject_unsafe_characters(normalized, field=field, multiline=multiline)
    if max_length is not None and len(normalized) > max_length:
        raise ValidationError(
            f"{field} cannot exceed {max_length} characters",
            field=field,
        )
    return normalized


def sanitize_required_text(
    value: str,
    *,
    field: str,
    max_length: int | None = None,
    multiline: bool = False,
) -> str:
    """Normalize a required plain-text field and raise if it is empty or unsafe."""
    cleaned = _normalize_plain_text(
        value,
        field=field,
        max_length=max_length,
        multiline=multiline,
    )
    if not cleaned:
        raise ValidationError(f"{field} cannot be empty", field=field)
    return cleaned


def sanitize_optional_text(
    value: str | None,
    *,
    field: str,
    max_length: int | None = None,
    multiline: bool = False,
) -> str | None:
    """Normalize an optional plain-text field; blank values become ``None``."""
    if value is None:
        return None
    cleaned = _normalize_plain_text(
        value,
        field=field,
        max_length=max_length,
        multiline=multiline,
    )
    return cleaned or None


def sanitize_tenant_slug(value: str, *, field: str = "tenant_slug") -> str:
    """Normalize and validate a tenant URL slug."""
    cleaned = sanitize_required_text(value, field=field, max_length=63).lower()
    if not _TENANT_SLUG_PATTERN.match(cleaned):
        raise ValidationError(
            f"Invalid {field} {value!r}: must be lowercase alphanumeric/hyphen characters",
            field=field,
        )
    return cleaned


def sanitize_timezone(value: str, *, field: str = "timezone") -> str:
    """Normalize and validate an IANA timezone identifier."""
    cleaned = sanitize_required_text(value, field=field, max_length=64)
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValidationError(f"Unknown IANA timezone: {cleaned!r}", field=field) from exc
    return cleaned


def sanitize_email_address(value: str, *, field: str = "email") -> str:
    """Normalize and validate an email address, rejecting header-breaking characters."""
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be a string", field=field)
    normalized = unicodedata.normalize("NFC", value).strip().lower()
    if (
        not normalized
        or len(normalized) > 255
        or any(
            char.isspace() or unicodedata.category(char) in _CONTROL_CATEGORIES
            for char in normalized
        )
        or not _EMAIL_PATTERN.match(normalized)
    ):
        raise ValidationError(f"Invalid email address: {value!r}", field=field)
    return normalized


def sanitize_http_url(
    value: str,
    *,
    field: str,
    max_length: int = 500,
) -> str:
    """Validate an absolute HTTP(S) URL while rejecting unsafe schemes and credentials."""
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be a string", field=field)
    raw = value.strip()
    if not raw:
        raise ValidationError(f"{field} cannot be empty", field=field)
    if len(raw) > max_length:
        raise ValidationError(f"{field} cannot exceed {max_length} characters", field=field)
    if any(
        char.isspace() or unicodedata.category(char) in _CONTROL_CATEGORIES for char in raw
    ):
        raise ValidationError(f"{field} contains disallowed characters", field=field)
    if "\\" in raw:
        raise ValidationError(f"{field} contains disallowed characters", field=field)
    try:
        parsed = urlsplit(raw)
        hostname = parsed.hostname
    except ValueError as exc:
        raise ValidationError(f"Invalid URL for {field}", field=field) from exc
    if parsed.scheme.lower() not in _ALLOWED_URL_SCHEMES:
        raise ValidationError(
            f"{field} must use an http:// or https:// URL",
            field=field,
        )
    if not parsed.netloc or not hostname:
        raise ValidationError(f"{field} must be an absolute URL", field=field)
    if parsed.username is not None or parsed.password is not None:
        raise ValidationError(
            f"{field} must not contain embedded credentials",
            field=field,
        )
    return raw


def sanitize_optional_http_url(
    value: str | None,
    *,
    field: str,
    max_length: int = 500,
) -> str | None:
    """Normalize an optional HTTP(S) URL; blank values become ``None``."""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return sanitize_http_url(value, field=field, max_length=max_length)


def scrub_header_text(value: str, *, max_length: int | None = None) -> str | None:
    """Remove control/newline characters from untrusted header values (e.g. User-Agent)."""
    if not isinstance(value, str):
        return None
    normalized = unicodedata.normalize("NFC", value)
    cleaned_chars: list[str] = []
    for char in normalized:
        if unicodedata.category(char) in _CONTROL_CATEGORIES or char in {"\r", "\n"}:
            cleaned_chars.append(" ")
        else:
            cleaned_chars.append(char)
    cleaned = " ".join("".join(cleaned_chars).split())
    if max_length is not None:
        cleaned = cleaned[:max_length]
    return cleaned.strip() or None


def scrub_log_text(value: str, *, max_length: int = 4096) -> str:
    """Best-effort control-character scrubbing for audit/log string values."""
    normalized = unicodedata.normalize("NFC", value)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "".join(
        char
        for char in normalized
        if char in _MULTILINE_ALLOWED
        or unicodedata.category(char) not in _CONTROL_CATEGORIES
    )
    return cleaned[:max_length]


def neutralize_csv_formula(value: str) -> str:
    """Prefix spreadsheet formula triggers so exported CSV cells are treated as text."""
    if not value:
        return value
    text = value.replace("\x00", "")
    if not text:
        return text
    stripped = text.lstrip(" \t\r\n")
    if (stripped and stripped[0] in _CSV_FORMULA_PREFIXES) or text[0] in {"\t", "\r"}:
        return f"'{text}"
    return text
