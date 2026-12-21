"""Outbound email port protocol and message value object."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class EmailMessage:
    """Structured outbound email payload."""

    to: tuple[str, ...]
    subject: str
    text_body: str
    html_body: str | None = None
    reply_to: str | None = None


@runtime_checkable
class MailerPort(Protocol):
    """Resilient outbound email delivery interface."""

    async def send(self, message: EmailMessage) -> None: ...
