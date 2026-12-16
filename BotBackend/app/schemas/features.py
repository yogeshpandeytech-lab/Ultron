from pydantic import BaseModel


class FeatureToggleRequest(BaseModel):
    is_active: bool


class FeatureResponse(BaseModel):
    feature_id: int
    feature_name: str
    is_active: bool

    class Config:
        from_attributes = True