# app/api/v1/email.py
from fastapi import APIRouter, Depends, Query
from app.core.email_review_tokens import verify_review_token
from app.api.deps import AdminDep, EmailRecordServiceDep, SendEmailServiceDep, DbDep, rate_limit
from app.schemas.email import (
    EmailListResponse,
    EmailDetail,
    EmailReviewResponse,
    EmailRequest,
    TemplateEmailRequest,
)
from app.api.response_factory import ResponseHandler
from app.schemas.api_response import ApiResponse
from app.core.exceptions import AuthError
from app.core.exceptions import EmailNotFoundError

router = APIRouter(
    prefix="/email",
    tags=["Emails"],
    dependencies=[Depends(rate_limit("email"))],
)


@router.get("/getClientDetectionEmails", response_model=ApiResponse[EmailListResponse])
async def list_emails(
    email_service: EmailRecordServiceDep,
    _admin: AdminDep,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, le=100, ge=1),
):
    offset = (page - 1) * page_size
    emails, total = await email_service.get_emails(limit=page_size, offset=offset)
    response = EmailListResponse(
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size,
        items=[EmailDetail.model_validate(e) for e in emails],
    )
    return ResponseHandler.success(message="Emails fetched successfully", status_code=200, data=response)


@router.get("/EmailReviewedBySales", response_model=ApiResponse[EmailReviewResponse])
async def mark_email_reviewed(
    email_service: EmailRecordServiceDep,
    email_id: int = Query(...),
    token: str = Query(...),
):
    if not verify_review_token(email_id, token):
        return ResponseHandler.html_error(message="Invalid or expired link", status_code=401)

    try:
        email, already_reviewed = await email_service.mark_email_reviewed(email_id=email_id)
    except EmailNotFoundError:
        return ResponseHandler.html_error(message="Email not found,This email is no longer available in the system and cannot be reviewed.", status_code=404)
    except Exception:
         return ResponseHandler.html_error(message="Something went wrong. Please try again or contact support..", status_code=500)
    if already_reviewed:
        return ResponseHandler.html_success(message="This lead was already marked as reviewed", status_code=200)

    return ResponseHandler.html_success(message="Lead marked as reviewed", status_code=200)


@router.post("/send", response_model=ApiResponse[dict])
async def send_raw_email(
    payload: EmailRequest,
    email_service: SendEmailServiceDep,
    _admin: AdminDep,
):
    await email_service.send(
        to=str(payload.to),
        subject=payload.subject,
        body=payload.body,
        is_html=payload.is_html,
    )
    return ResponseHandler.success(message="Email sent successfully", status_code=200, data={"to": str(payload.to)})


@router.post("/send-template", response_model=ApiResponse[dict])
async def send_template_email(
    payload: TemplateEmailRequest,
    email_service: SendEmailServiceDep,
    _admin: AdminDep,
):
    highlight_dicts = (
        [{"label": h.label, "value": h.value} for h in payload.highlight_items]
        if payload.highlight_items
        else None
    )
    await email_service.send_template(
        to=str(payload.to),
        subject=payload.subject,
        title=payload.title,
        greeting=payload.greeting,
        body_lines=payload.body_lines,
        highlight_items=highlight_dicts,
        button_text=payload.button_text,
        button_url=payload.button_url,
        accent_color=payload.accent_color,
        preheader=payload.preheader,
        brand_name=payload.brand_name,
    )
    return ResponseHandler.success(message="Template email sent successfully", status_code=200, data={"to": str(payload.to)})