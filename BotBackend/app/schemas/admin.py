from pydantic import BaseModel, Field

from app.schemas.auth import UserRole


class GuestStatusRequest(BaseModel):
    is_guest: bool


class FeaturePermissionRequest(BaseModel):
    feature_name: str = Field(min_length=1, max_length=255)
    is_active: bool


class UserPermissionResponse(BaseModel):
    feature_name: str
    is_active: bool