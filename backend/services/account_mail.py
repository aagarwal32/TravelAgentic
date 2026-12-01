"""Delivery boundary for transactional account email."""
import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Protocol

from core.config import settings


class Mailer(Protocol):
    def send(self, recipient: str, subject: str, body: str) -> None: ...


class ConsoleMailer:
    def send(self, recipient: str, subject: str, body: str) -> None:
        print(f"To: {recipient}\nSubject: {subject}\n\n{body}", flush=True)


class SMTPMailer:
    def send(self, recipient: str, subject: str, body: str) -> None:
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = settings.EMAIL_FROM, recipient, subject
        message.set_content(body)
        context = ssl.create_default_context()
        if settings.SMTP_SECURITY == "ssl":
            transport = smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, context=context, timeout=10)
        else:
            transport = smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10)
        with transport as smtp:
            if settings.SMTP_SECURITY == "starttls":
                smtp.starttls(context=context)
            if settings.SMTP_USERNAME:
                smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD.get_secret_value())
            smtp.send_message(message)


def get_mailer() -> Mailer:
    return SMTPMailer() if settings.EMAIL_BACKEND == "smtp" else ConsoleMailer()


def deliver_link(mailer: Mailer, email: str, purpose: str, token: str) -> None:
    verify = purpose == "verify-email"
    subject = "Verify your TravelAgentic email" if verify else "Reset your TravelAgentic password"
    action = ("Enter your signup password to confirm your email within 24 hours." if verify
              else "Choose a new password within 30 minutes.")
    link = f"{str(settings.AUTH_PUBLIC_URL).rstrip('/')}/{purpose}#token={token}"
    try:
        mailer.send(email, subject, f"{action}\n\n{link}\n\nIf you did not request this, ignore this email.")
    except (OSError, smtplib.SMTPException):
        # A provider error can contain recipient or message data. Keep logs free of both.
        logging.getLogger(__name__).error("Account email delivery failed. Check the SMTP service.")
