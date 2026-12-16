from enum import IntEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.core.password_policy import validate_password_strength


class UserRole(IntEnum):
    USER = 2
    ADMIN = 4


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str | None = Field(default=None, max_length=255)
    role: UserRole = UserRole.USER

    @field_validator("password")
    @classmethod
    def password_is_strong(cls, value: str) -> str:
        return validate_password_strength(value)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=20, max_length=256)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("password")
    @classmethod
    def password_is_strong(cls, value: str) -> str:
        return validate_password_strength(value)


class ChangePasswordRequest(BaseModel):
    email: EmailStr | None = None
    old_password: str = Field(min_length=1)
    new_password: str = Field(min_length=8, max_length=128)

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    @model_validator(mode="before")
    @classmethod
    def normalize_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            d = dict(data)
            if "old_password" not in d:
                d["old_password"] = d.get("oldpassword") or d.get("oldPassword") or d.get("currentPassword") or d.get("current_password") or ""
            if "new_password" not in d:
                d["new_password"] = d.get("newpassword") or d.get("newPassword") or ""
            return d
        return data

    @field_validator("new_password")
    @classmethod
    def password_is_strong(cls, value: str) -> str:
        return validate_password_strength(value)


class ChangePasswordResponse(BaseModel):
    success: bool = True
    result: int = 1
    result_value: str = "Password changed successfully"
    message: str = "Password changed successfully"


class GetOtpRequest(BaseModel):
    email: EmailStr | None = None
    Email: EmailStr | None = None

    model_config = ConfigDict(extra="ignore")

    @property
    def target_email(self) -> str:
        return str(self.email or self.Email or "")


class VerifyOtpRequest(BaseModel):
    email: EmailStr | None = None
    Email: EmailStr | None = None
    otp: str | None = None
    Otp: str | None = None

    model_config = ConfigDict(extra="ignore")

    @property
    def target_email(self) -> str:
        return str(self.email or self.Email or "")

    @property
    def target_otp(self) -> str:
        return str(self.otp or self.Otp or "")


class UpdatePasswordRequest(BaseModel):
    email: EmailStr | None = None
    Email: EmailStr | None = None
    new_password: str | None = None
    newpassword: str | None = None
    newPassword: str | None = None
    password: str | None = None

    model_config = ConfigDict(extra="ignore")

    @property
    def target_email(self) -> str:
        return str(self.email or self.Email or "")

    @property
    def target_password(self) -> str:
        val = self.new_password or self.newpassword or self.newPassword or self.password or ""
        return validate_password_strength(val)


class UserProfileResponse(BaseModel):
    id: int
    email: EmailStr
    name: str | None
    unique_identity: str
    is_guest: bool
    role: UserRole

    @field_validator("role", mode="before")
    @classmethod
    def normalize_role(cls, value: object) -> UserRole:
        if value in ("user", "2", 2):
            return UserRole.USER
        if value in ("admin", "4", 4):
            return UserRole.ADMIN
        raise ValueError("Unsupported user role")

    class Config:
        from_attributes = True


class AuthResponse(BaseModel):
    success: bool
    message: str
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserProfileResponse


class RegistrationResponse(BaseModel):
    success: bool
    message: str
    user: UserProfileResponse


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1)
