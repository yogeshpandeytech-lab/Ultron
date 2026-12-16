# app/api/v1/user.py
from fastapi import APIRouter, Depends, HTTPException, Request, status
from app.api.deps import rate_limit, UserRepositoryDep
from app.core.middleware.jwt_handler import get_user_id_from_bearer
from app.schemas.auth import UserProfileResponse
from app.schemas.api_response import ApiResponse
from app.api.response_factory import ResponseHandler

router = APIRouter(
    prefix="/user",
    tags=["Users"],
    dependencies=[Depends(rate_limit("user"))],
)


@router.get("/me", response_model=ApiResponse[UserProfileResponse])
async def get_my_profile(
    user_repo: UserRepositoryDep,
    user_id: str | None = Depends(get_user_id_from_bearer),
) -> ApiResponse[UserProfileResponse]:
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    user = await user_repo.get_by_id(int(user_id))
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    profile = UserProfileResponse(
        id=user.id,
        email=user.email,
        name=user.name,
        unique_identity=user.unique_identity,
        is_guest=user.is_guest,
        role=user.role,
    )
    return ResponseHandler.success(message="Profile fetched successfully", status_code=200, data=profile)
