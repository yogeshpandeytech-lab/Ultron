from datetime import datetime
from pydantic import BaseModel, ConfigDict, EmailStr


class EmailRequest(BaseModel):
    """For the raw send() endpoint — unchanged."""
    to: EmailStr
    subject: str
    body: str
    is_html: bool = False


class HighlightItem(BaseModel):
    label: str
    value: str


class TemplateEmailRequest(BaseModel):
    """For the send_template() endpoint — mirrors send_template()'s parameters."""
    to: EmailStr
    subject: str
    title: str
    greeting: str | None = None
    body_lines: list[str]
    highlight_items: list[HighlightItem] | None = None
    button_text: str | None = None
    button_url: str | None = None
    accent_color: str = "#2563eb"
    preheader: str | None = None
    brand_name: str | None = None  # None = settings.brand_line


class EmailDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email_text: str
    user_id: int
    email_to: str
    email_from: str
    is_review: bool
    email_status: str
    intent: str | None
    created_at: datetime
    created_by: str

    
class EmailListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    total_pages: int
    items: list[EmailDetail]

class EmailReviewResponse(BaseModel):
    message: str