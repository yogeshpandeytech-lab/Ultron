"""Email service — ONE function for raw sends, ONE shared template for everything
else (welcome, login notice, escalation alert, any future email type).

Drop-in usage:
    await email.send_template_safe(
        to=user.email, subject="Welcome!",
        title="Welcome!",
        greeting="Hi Acme Corp,",
        body_lines=["Your account is ready."],
        button_text="Go to Dashboard", button_url="https://app.example.com/dashboard",
    )
"""
import logging
from datetime import date
from jinja2 import Environment, FileSystemLoader
from app.config import settings
from app.providers.email.base import EmailMessage, EmailProvider

logger = logging.getLogger(__name__)

TEMPLATE_DIR = settings.APP_DIR / "templates" / "emails"
_jinja_env = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=True)


class EmailService:
    def __init__(self, provider: EmailProvider) -> None:
        self._provider = provider

    # ------------------------------------------------------------- raw send

    async def send(
        self, *, to: str, subject: str, body: str, is_html: bool = False, text_fallback: str | None = None
    ) -> None:
        message = EmailMessage(
            to=to,
            subject=subject,
            html_body=body if is_html else f"<pre>{body}</pre>",
            text_body=text_fallback if is_html and text_fallback else (body if not is_html else ""),
        )
        await self._provider.send(message)

    async def send_safe(
        self, *, to: str, subject: str, body: str, is_html: bool = False, text_fallback: str | None = None
    ) -> None:
        """Use for BackgroundTasks — swallows failures (already logged by the
        provider's retry logic) so they never escape as unhandled exceptions
        after the HTTP response has already been sent."""
        try:
            await self.send(to=to, subject=subject, body=body, is_html=is_html, text_fallback=text_fallback)
        except Exception:
            logger.error("Background email send ultimately failed", extra={"to": to, "subject": subject})

    # -------------------------------------------------------- shared template

    async def send_template(
        self,
        *,
        to: str,
        subject: str,
        title: str,
        greeting: str | None = None,
        body_lines: list[str],
        highlight_items: list[dict[str, str]] | None = None,  # [{"label": "Visitor", "value": "v1"}]
        button_text: str | None = None,
        button_url: str | None = None,
        accent_color: str = "#2563eb",  # blue default; use "#dc2626" for alerts
        preheader: str | None = None,
        brand_name: str | None = None,  # None = settings.brand_line ("ULTRON — Assistant of <owner>")
    ) -> None:
        """The ONE template for every email type. Pass different content;
        layout and styling stay consistent across welcome/login/notification/alert."""
        template = _jinja_env.get_template("base.html")
        html = template.render(
            title=title,
            greeting=greeting,
            body_lines=body_lines or [],
            highlight_items=highlight_items,
            button_text=button_text,
            button_url=button_url,
            accent_color=accent_color,
            preheader=preheader,
            brand_name=brand_name or settings.brand_line,
            current_year=date.today().year,
        )
        plain_lines = []
        if greeting:
            plain_lines.append(greeting)
        if body_lines:
            plain_lines.extend(body_lines)
        if highlight_items:
            for item in highlight_items:
                plain_lines.append(f"{item.get('label')}: {item.get('value')}")
        if button_text and button_url:
            plain_lines.append(f"{button_text}: {button_url}")
        plain_text = "\n\n".join(plain_lines)

        await self.send(to=to, subject=subject, body=html, is_html=True, text_fallback=plain_text)

    async def send_template_safe(self, **kwargs) -> None:
        """Same as send_template but safe for BackgroundTasks."""
        try:
            await self.send_template(**kwargs)
        except Exception:
            logger.error("Background template email failed", extra={"to": kwargs.get("to")}, exc_info=True)