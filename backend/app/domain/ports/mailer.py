"""Outbound email port protocol and message value object."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.domain.exceptions import ValidationError
from app.domain.sanitization import (
    sanitize_email_address,
    sanitize_required_text,
    scrub_log_text,
)


@dataclass(frozen=True, slots=True)
class EmailMessage:
    """Structured, validated outbound email payload."""

    to: tuple[str, ...]
    subject: str
    text_body: str
    html_body: str | None = None
    reply_to: str | None = None

    def __post_init__(self) -> None:
        raw_to = self.to
        if isinstance(raw_to, str):
            raise ValidationError("to must be a sequence of email addresses", field="to")
        try:
            recipients = tuple(raw_to)
        except TypeError as exc:
            raise ValidationError("to must be a sequence of email addresses", field="to") from exc
        if not recipients:
            raise ValidationError("to must contain at least one recipient", field="to")
        normalized_to = tuple(
            sanitize_email_address(recipient, field="to") for recipient in recipients
        )
        object.__setattr__(self, "to", normalized_to)

        object.__setattr__(
            self,
            "subject",
            sanitize_required_text(self.subject, field="subject", max_length=998),
        )
        if not isinstance(self.text_body, str):
            raise ValidationError("text_body must be a string", field="text_body")
        object.__setattr__(
            self,
            "text_body",
            scrub_log_text(self.text_body, max_length=500_000),
        )
        if self.html_body is not None:
            if not isinstance(self.html_body, str):
                raise ValidationError("html_body must be a string", field="html_body")
            object.__setattr__(
                self,
                "html_body",
                scrub_log_text(self.html_body, max_length=500_000),
            )
        if self.reply_to is not None:
            if not isinstance(self.reply_to, str):
                raise ValidationError("reply_to must be a string", field="reply_to")
            normalized_reply = (
                sanitize_email_address(self.reply_to, field="reply_to")
                if self.reply_to.strip()
                else None
            )
            object.__setattr__(self, "reply_to", normalized_reply)


@runtime_checkable
class MailerPort(Protocol):
    """Resilient outbound email delivery interface."""

    async def send(self, message: EmailMessage) -> None: ...
