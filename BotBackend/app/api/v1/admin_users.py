from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks

from app.api.deps import AdminDep, SendEmailServiceDep, UserRepositoryDep
from app.core.exceptions import RequestError
from app.schemas.admin import FeaturePermissionRequest, GuestStatusRequest, UserPermissionResponse
from app.schemas.auth import UserProfileResponse

router = APIRouter(prefix="/admin/users", tags=["Admin users"])


def _profile(user) -> UserProfileResponse:
    return UserProfileResponse(
        id=user.id,
        email=user.email,
        name=user.name,
        unique_identity=user.unique_identity,
        is_guest=user.is_guest,
        role=user.role,
    )


@router.get("")
async def list_users(
    _admin: AdminDep,
    users: UserRepositoryDep,
) -> list[UserProfileResponse]:
    return [_profile(user) for user in await users.list_users()]


@router.patch("/{user_id}/approve")
async def approve_user(
    user_id: int,
    payload: GuestStatusRequest,
    background_tasks: BackgroundTasks,
    _admin: AdminDep,
    users: UserRepositoryDep,
    email_service: SendEmailServiceDep,
) -> UserProfileResponse:
    user = await users.get_by_id(user_id)
    if user is None:
        raise RequestError("User not found", status_code=404)
    await users.set_guest_status(user, payload.is_guest)
    await users.commit_user_change()
    approved = not payload.is_guest
    background_tasks.add_task(
        email_service.send_template_safe,
        to=user.email,
        subject="Your account has been approved" if approved else "Your account approval was revoked",
        title="Account approved" if approved else "Account approval revoked",
        greeting=f"Hi {user.name or user.email},",
        body_lines=[
            "An administrator approved your account. You can now log in."
            if approved
            else "An administrator changed your account back to pending approval. Please contact an administrator.",
        ],
    )
    return _profile(user)


@router.put("/{user_id}/features")
async def set_user_feature(
    user_id: int,
    payload: FeaturePermissionRequest,
    _admin: AdminDep,
    users: UserRepositoryDep,
) -> UserPermissionResponse:
    user = await users.get_by_id(user_id)
    if user is None:
        raise RequestError("User not found", status_code=404)
    await users.set_feature(user_id, payload.feature_name, payload.is_active)
    await users.commit_user_change()
    return UserPermissionResponse(
        feature_name=payload.feature_name,
        is_active=payload.is_active,
    )


@router.get("/{user_id}/features")
async def get_user_features(
    user_id: int,
    _admin: AdminDep,
    users: UserRepositoryDep,
) -> list[UserPermissionResponse]:
    user = await users.get_by_id(user_id)
    if user is None:
        raise RequestError("User not found", status_code=404)
    return [
        UserPermissionResponse(feature_name=name, is_active=active)
        for name, active in await users.list_user_features(user_id)
    ]