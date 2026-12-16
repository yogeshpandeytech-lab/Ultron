# app/providers/email/dummy.py
"""Dev/test provider — logs instead of sending. Default in local dev."""
import logging
import re

from app.providers.email.base import EmailMessage, EmailProvider

logger = logging.getLogger(__name__)


class DummyEmailProvider(EmailProvider):
    async def send(self, message: EmailMessage) -> None:
        content = message.text_body or message.html_body or ""
        links = re.findall(r'https?://[^\s<>"]+|www\.[^\s<>"]+', content)
        links_str = f" | Action Links: {', '.join(links)}" if links else ""

        logger.info(
            "=== [DEV EMAIL DISPATCH] To: %s | Subject: '%s'%s ===",
            message.to,
            message.subject,
            links_str,
            extra={"to": message.to, "subject": message.subject, "links": links},
        )