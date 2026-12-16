from fastapi import APIRouter, Depends, Query
from app.core.email_review_tokens import verify_review_token
from app.api.deps import AdminDep
from app.schemas.email import EmailListResponse, EmailDetail, EmailReviewResponse
from app.api.response_factory import ResponseHandler
from app.schemas.api_response import ApiResponse
from app.core.exceptions import AuthError
from app.core.exceptions import EmailNotFoundError
from app.schemas.client import ClientDetail
from app.api.deps import ClientServiceDep, DbDep, rate_limit
from datetime import datetime


router = APIRouter(
    prefix="/client",
    tags=["Clients"],
    dependencies=[Depends(rate_limit("client"))],
)

@router.get("/getClientDetailsByUserIdAndDatetime", response_model=ApiResponse[ClientDetail])
async def get_client_details_by_user_id_and_datetime(
    client_service: ClientServiceDep,
    _admin: AdminDep,
    user_id: int = Query(...),
    created_at: datetime = Query(..., description="created_at timestamp from the email"),
    window_minutes: int = Query(default=5, ge=1, le=60, description="Tolerance window in minutes"),
):
    client = await client_service.get_client_by_user_id_near_created_at(
          user_id=user_id, created_at=created_at, window_minutes=window_minutes
    )
    return ResponseHandler.success(
        message="Client details fetched successfully",
        status_code=200,
        data=ClientDetail.model_validate(client),
    )