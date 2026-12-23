from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
import logging

from app.api.deps import AdminDep, AuthServiceDep, SendEmailServiceDep, rate_limit
from app.config import settings
from app.schemas.auth import (
    AuthResponse,
    ChangePasswordRequest,
    ChangePasswordResponse,
    ForgotPasswordRequest,
    GetOtpRequest,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    RegistrationResponse,
    ResetPasswordRequest,
    UpdatePasswordRequest,
    UserProfileResponse,
    VerifyOtpRequest,
)
from app.services.routes.auth_service import AuthResult

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Auth"], dependencies=[Depends(rate_limit("auth"))])


def _response(result: AuthResult, message: str) -> AuthResponse:
    user = result.user
    return AuthResponse(success=True, message=message, access_token=result.access_token,
                        refresh_token=result.refresh_token,
                        user=UserProfileResponse(id=user.id, email=user.email, name=user.name,
                                                 unique_identity=user.unique_identity, is_guest=user.is_guest,
                                                 role=user.role))


@router.post("/register", status_code=status.HTTP_403_FORBIDDEN)
async def register() -> None:
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Registration is disabled. ULTRON is configured in single-owner mode.",
    )


@router.post("/login", response_model=AuthResponse)
async def login(payload: LoginRequest, request: Request, svc: AuthServiceDep) -> AuthResponse:
    client_ip = request.client.host if request.client else "127.0.0.1"
    return _response(
        await svc.login(email=str(payload.email), password=payload.password, client_ip=client_ip),
        "Login successful",
    )


@router.post("/forgot-password")
async def forgot_password(
    payload: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    svc: AuthServiceDep,
    email_service: SendEmailServiceDep,
) -> dict:
    token = await svc.create_password_reset_token(email=str(payload.email))
    response_data: dict = {
        "success": True,
        "message": "If an account exists for this email, a password reset link has been sent.",
    }
    if token is not None:
        from urllib.parse import quote

        reset_url = f"{settings.PASSWORD_RESET_URL}?token={quote(token)}"
        # Never log the link or the address: the token in it resets the password.
        logger.info("Password reset link created and queued for email")
        if settings.DEBUG:
            response_data["debug_reset_url"] = reset_url

        background_tasks.add_task(
            email_service.send_template_safe,
            to=str(payload.email),
            subject="Reset your password",
            title="Password reset requested",
            greeting="Hello,",
            body_lines=[
                "We received a request to reset your password.",
                "Use the secure one-time link below to choose a new password.",
                "This link expires in 15 minutes and can only be used once.",
            ],
            button_text="Set new password",
            button_url=reset_url,
        )
    return response_data


@router.post("/reset-password")
async def reset_password(
    payload: ResetPasswordRequest,
    svc: AuthServiceDep,
) -> dict:
    await svc.reset_password(token=payload.token, password=payload.password)
    return {"success": True, "message": "Password updated successfully. You can now log in."}


@router.post("/change-password", response_model=ChangePasswordResponse)
# Same as /change-password (the desktop app uses that one); this name is kept because the older
# ChatBot admin and client web apps (Desktop\ChatBoT) still call it.
@router.post("/ChangePasswordByOldPassword", response_model=ChangePasswordResponse)
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    svc: AuthServiceDep,
) -> ChangePasswordResponse:
    email = str(payload.email) if payload.email else None
    if not email:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            try:
                from app.core.security import decode_token
                token_data = decode_token(auth_header.split(" ", 1)[1], expected_type="access")
                email = token_data.get("email") or token_data.get("http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name")
            except Exception:
                pass
    if not email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email is required to change password",
        )
    await svc.change_password_by_old_password(
        email=email,
        old_password=payload.old_password,
        new_password=payload.new_password,
    )
    return ChangePasswordResponse(
        success=True,
        result=1,
        result_value="Password changed successfully",
        message="Password changed successfully",
    )


# OTP password reset: GetOtpOnEmail -> VerifyOtp -> UpdatePassword. The desktop app resets passwords with
# /forgot-password + /reset-password instead; these three stay for the older ChatBot web apps.
@router.post("/GetOtpOnEmail")
@router.post("/admin/GetOtpOnEmail")
async def get_otp_on_email(
    payload: GetOtpRequest,
    background_tasks: BackgroundTasks,
    svc: AuthServiceDep,
    email_service: SendEmailServiceDep,
) -> dict:
    target_email = payload.target_email
    if not target_email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email is required")
    otp = await svc.create_email_otp(email=target_email)
    logger.info("Verification code created and queued for email")  # never log the code or the address
    background_tasks.add_task(
        email_service.send_template_safe,
        to=target_email,
        subject="Your verification code",
        title="Verification Code",
        greeting="Hello,",
        body_lines=[
            f"Your one-time verification code is: {otp}",
            "This code is valid for 10 minutes.",
        ],
    )
    res = {
        "success": True,
        "result": 1,
        "result_value": "OTP sent successfully",
        "message": "OTP sent to email",
    }
    if settings.DEBUG:
        res["debug_otp"] = otp
    return res


@router.post("/VerifyOtp")
async def verify_otp(payload: VerifyOtpRequest, svc: AuthServiceDep) -> dict:
    if not payload.target_email or not payload.target_otp:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email and OTP are required")
    valid = await svc.verify_email_otp(email=payload.target_email, otp=payload.target_otp)
    if not valid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired OTP")
    return {
        "success": True,
        "result": 1,
        "result_value": "OTP verified successfully",
        "message": "OTP verified successfully",
    }


@router.post("/UpdatePassword")
async def update_password(payload: UpdatePasswordRequest, svc: AuthServiceDep) -> dict:
    target_email = payload.target_email
    if not target_email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email is required")
    target_pwd = payload.target_password
    await svc.update_password_direct(email=target_email, new_password=target_pwd)
    return {
        "success": True,
        "result": 1,
        "result_value": "Password updated successfully",
        "message": "Password updated successfully",
    }


@router.post("/refresh", response_model=AuthResponse)
async def refresh(payload: RefreshRequest, svc: AuthServiceDep) -> AuthResponse:
    return _response(await svc.refresh(payload.refresh_token), "Token refreshed")


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(payload: RefreshRequest, svc: AuthServiceDep) -> None:
    await svc.logout(payload.refresh_token)
