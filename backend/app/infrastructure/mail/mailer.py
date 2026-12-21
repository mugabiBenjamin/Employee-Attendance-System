"""Outbound mail adapters implementing ``app.domain.ports.MailerPort``."""

from __future__ import annotations

import logging
from email.message import EmailMessage as MimeEmailMessage

import aiosmtplib

from app.domain.exceptions import ExternalServiceError
from app.domain.ports.mailer import EmailMessage
from app.infrastructure.config.settings import Settings

logger = logging.getLogger(__name__)


class LogMailer:
    """Development/fallback mailer that logs messages and optionally records them in memory."""

    def __init__(self, *, record_sent: bool = False) -> None:
        self._record_sent = record_sent
        self.sent_messages: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        logger.info(
            "Outbound email dispatched via LogMailer",
            extra={
                "to": list(message.to),
                "subject": message.subject,
                "has_html": message.html_body is not None,
            },
        )
        if self._record_sent:
            self.sent_messages.append(message)


class SmtpMailer:
    """Async SMTP mailer backed by ``aiosmtplib`` (extended with retry/breaker in Phase 5)."""

    def __init__(
        self,
        *,
        host: str,
        port: int = 587,
        username: str | None = None,
        password: str | None = None,
        sender: str = "noreply@example.com",
        use_tls: bool = True,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._sender = sender
        self._use_tls = use_tls
        self._timeout_seconds = timeout_seconds

    async def send(self, message: EmailMessage) -> None:
        mime = MimeEmailMessage()
        mime["From"] = self._sender
        mime["To"] = ", ".join(message.to)
        mime["Subject"] = message.subject
        if message.reply_to:
            mime["Reply-To"] = message.reply_to
        mime.set_content(message.text_body)
        if message.html_body:
            mime.add_alternative(message.html_body, subtype="html")

        try:
            await aiosmtplib.send(
                mime,
                hostname=self._host,
                port=self._port,
                username=self._username,
                password=self._password,
                start_tls=self._use_tls,
                timeout=self._timeout_seconds,
            )
        except Exception as exc:
            raise ExternalServiceError(
                f"Failed to send email via SMTP: {exc}",
                service_name="smtp",
            ) from exc


def create_mailer_from_settings(settings: Settings) -> LogMailer | SmtpMailer:
    """Return ``SmtpMailer`` when ``SMTP_HOST`` is configured, otherwise ``LogMailer``."""
    if settings.smtp_host:
        return SmtpMailer(
            host=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_username,
            password=settings.smtp_password,
            sender=settings.smtp_from,
            use_tls=settings.smtp_use_tls,
            timeout_seconds=settings.smtp_timeout_seconds,
        )
    return LogMailer()
