"""SMTP email provider (Gmail/Outlook/any SMTP server), async via aiosmtplib.
Production-grade: TLS, retry with backoff, timeout, proper error mapping."""
import asyncio
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import aiosmtplib

from app.config import settings
from app.core.exceptions  import ProviderError
from app.providers.email.base import EmailMessage, EmailProvider

logger = logging.getLogger(__name__)

MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = [1, 3, 8]   # exponential-ish backoff between attempts


class SMTPEmailProvider(EmailProvider):
    async def send(self, message: EmailMessage) -> None:
        if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
            raise ProviderError("SMTP credentials (SMTP_USER / SMTP_PASSWORD) are not configured in settings.")
        mime = self._build_mime(message)

        last_error: Exception | None = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                await aiosmtplib.send(
                    mime,
                    hostname=settings.SMTP_HOST,
                    port=settings.SMTP_PORT,
                    username=settings.SMTP_USER,
                    password=settings.SMTP_PASSWORD,
                    start_tls=settings.SMTP_USE_TLS,
                    timeout=10,
                )
                logger.info(
                    "Email sent",
                    extra={"to": message.to, "subject": message.subject, "attempt": attempt},
                )
                return
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "Email send attempt failed, will retry" if attempt < MAX_RETRIES else "Email send failed permanently",
                    extra={"to": message.to, "attempt": attempt, "error": type(exc).__name__},
                    exc_info=(attempt == MAX_RETRIES),   # full traceback only on final failure
                )
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(RETRY_BACKOFF_SECONDS[attempt - 1])

        raise ProviderError(f"Failed to send email to {message.to} after {MAX_RETRIES} attempts: {last_error}") from last_error

    @staticmethod
    def _build_mime(message: EmailMessage) -> MIMEMultipart:
        mime = MIMEMultipart("alternative")
        mime["From"] = settings.SMTP_FROM_EMAIL or settings.SMTP_USER or "no-reply@nexus.local"
        mime["To"] = message.to
        mime["Subject"] = message.subject
        if message.reply_to:
            mime["Reply-To"] = message.reply_to

        # Plain-text MUST come before HTML in a multipart/alternative — email
        # clients render the LAST compatible part they support, so HTML wins
        # when available but text is the fallback.
        mime.attach(MIMEText(message.text_body, "plain"))
        mime.attach(MIMEText(message.html_body, "html"))
        return mime