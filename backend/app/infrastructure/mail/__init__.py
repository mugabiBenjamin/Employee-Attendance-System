"""Outbound mail infrastructure package."""

from app.infrastructure.mail.mailer import LogMailer, SmtpMailer, create_mailer_from_settings

__all__ = ["LogMailer", "SmtpMailer", "create_mailer_from_settings"]
