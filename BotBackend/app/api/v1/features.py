from fastapi import APIRouter, Depends
from app.schemas.features import FeatureToggleRequest
from app.api.response_factory import ResponseHandler
from app.api.deps import AdminDep, FeaturesServiceDep, rate_limit

router = APIRouter(
    prefix="/features",
    tags=["features"],
    dependencies=[Depends(rate_limit("features"))],
)


@router.patch("/{feature_id}/toggle")
async def toggle_feature(
    feature_id: int,
    payload: FeatureToggleRequest,
    feature_service: FeaturesServiceDep,
    _admin: AdminDep,
):
    result = await feature_service.toggle_feature(feature_id, payload.is_active)
    return ResponseHandler.success(data=result.model_dump(), message="Feature updated")


@router.get("/getAllfeatures")
async def get_features(feature_service: FeaturesServiceDep, _admin: AdminDep):
    result = await feature_service.list_features()
    return ResponseHandler.success(data=[r.model_dump() for r in result], message="Features fetched")
