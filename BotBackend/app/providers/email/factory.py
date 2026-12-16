import logging

from app.config import settings
from app.providers.email.base import EmailProvider

logger = logging.getLogger(__name__)


def make_email_provider() -> EmailProvider:
    match settings.EMAIL_PROVIDER:
        case "smtp":
            if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
                if settings.DEBUG or settings.ENVIRONMENT == "development":
                    logger.warning(
                        "SMTP credentials (SMTP_USER/SMTP_PASSWORD) are not configured. "
                        "Falling back to DummyEmailProvider so local development and password resets work seamlessly."
                    )
                    from app.providers.email.dummy import DummyEmailProvider
                    return DummyEmailProvider()
            from app.providers.email.smtp import SMTPEmailProvider
            return SMTPEmailProvider()
        case "dummy":
            from app.providers.email.dummy import DummyEmailProvider
            return DummyEmailProvider()
        case other:
            raise ValueError(f"Unknown EMAIL_PROVIDER: {other}")