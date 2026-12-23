"""Outbound mail adapters implementing ``app.domain.ports.MailerPort`` with resilience."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from email.message import EmailMessage as MimeEmailMessage

import aiosmtplib

from app.domain.exceptions import ExternalServiceError
from app.domain.ports.mailer import EmailMessage, MailerPort
from app.domain.sanitization import sanitize_email_address, sanitize_required_text
from app.infrastructure.config.settings import Settings
from app.infrastructure.resilience.circuit_breaker import CircuitBreaker
from app.infrastructure.resilience.retry import retry_with_backoff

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
    """Resilient async SMTP mailer wrapped with timeout, bounded jittered retries, & breaker."""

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
        max_attempts: int = 3,
        retry_base_delay: float = 0.1,
        retry_max_delay: float = 2.0,
        circuit_breaker: CircuitBreaker | None = None,
        fallback_mailer: MailerPort | None = None,
        raise_on_failure: bool = False,
        transport_send: Callable[[MimeEmailMessage], Awaitable[None]] | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._sender = sender
        self._use_tls = use_tls
        self._timeout_seconds = timeout_seconds
        self._max_attempts = max_attempts
        self._retry_base_delay = retry_base_delay
        self._retry_max_delay = retry_max_delay
        self._breaker = circuit_breaker or CircuitBreaker(
            name="smtp",
            failure_threshold=3,
            recovery_timeout=30.0,
        )
        self._fallback: MailerPort = fallback_mailer or LogMailer()
        self._raise_on_failure = raise_on_failure
        self._transport_send = transport_send
        self._sleep_fn = sleep_fn

    @property
    def circuit_breaker(self) -> CircuitBreaker:
        return self._breaker

    @property
    def fallback_mailer(self) -> MailerPort:
        return self._fallback

    def _build_mime(self, message: EmailMessage) -> MimeEmailMessage:
        mime = MimeEmailMessage()
        mime["From"] = sanitize_email_address(self._sender, field="sender")
        mime["To"] = ", ".join(
            sanitize_email_address(recipient, field="to") for recipient in message.to
        )
        mime["Subject"] = sanitize_required_text(
            message.subject, field="subject", max_length=998
        )
        if message.reply_to:
            mime["Reply-To"] = sanitize_email_address(message.reply_to, field="reply_to")
        mime.set_content(message.text_body)
        if message.html_body:
            mime.add_alternative(message.html_body, subtype="html")
        return mime

    async def _send_once(self, mime: MimeEmailMessage) -> None:
        if self._transport_send is not None:
            await self._transport_send(mime)
            return
        await aiosmtplib.send(
            mime,
            hostname=self._host,
            port=self._port,
            username=self._username,
            password=self._password,
            start_tls=self._use_tls,
            timeout=self._timeout_seconds,
        )

    async def send(self, message: EmailMessage) -> None:
        mime = self._build_mime(message)

        async def _attempt_with_retries() -> None:
            await retry_with_backoff(
                lambda: self._send_once(mime),
                max_attempts=self._max_attempts,
                base_delay=self._retry_base_delay,
                max_delay=self._retry_max_delay,
                timeout_seconds=self._timeout_seconds,
                retryable_exceptions=(
                    TimeoutError,
                    ConnectionError,
                    OSError,
                    aiosmtplib.SMTPException,
                ),
                sleep_fn=self._sleep_fn,
                operation_name="smtp.send",
            )

        async def _fallback_handler(exc: BaseException) -> None:
            logger.warning(
                "SMTP delivery degraded; falling back to LogMailer (breaker=%s): %s",
                self._breaker.state.value,
                exc,
            )
            await self._fallback.send(message)

        if self._raise_on_failure:
            try:
                await self._breaker.call(_attempt_with_retries)
            except ExternalServiceError:
                raise
            except Exception as exc:
                raise ExternalServiceError(
                    f"Failed to send email via SMTP: {exc}",
                    service_name="smtp",
                ) from exc
            return

        await self._breaker.call(_attempt_with_retries, fallback=_fallback_handler)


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
