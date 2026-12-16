import logging
import time
from app.repository.redis_repository import RedisRepository
from app.repository.sql.features_repo import FeaturesRepository
from app.schemas.features import FeatureResponse
from app.core.exceptions import FeatureNotFoundError, MSSQLError

logger = logging.getLogger(__name__)

_local_feature_cache: dict[str, tuple[bool, float]] = {}
_LOCAL_FEATURE_CACHE_TTL = 60.0  # seconds


class FeaturesService:
    def __init__(self, feature_repo: FeaturesRepository) -> None:
        self._feature_repo = feature_repo
        self._redis_repo = RedisRepository() 

    async def toggle_feature(self, feature_id: int, is_active: bool) -> FeatureResponse:
        try:
            feature = await self._feature_repo.set_active_by_id(feature_id, is_active)
            _local_feature_cache.pop(feature.feature_name, None)
            try:
                await self._redis_repo.set_isAgent_feature_active(feature.feature_name, is_active)
            except Exception:
                logger.error("error in redis when setting feature active status")
        except FeatureNotFoundError:
            raise
        except Exception as e:
            raise MSSQLError(details={"reason": str(e)}) from e
        return FeatureResponse.model_validate(feature)

    async def list_features(self) -> list[FeatureResponse]:
        try:
            features = await self._feature_repo.list_all()
        except Exception as e:
            raise MSSQLError(details={"reason": str(e)}) from e
        return [FeatureResponse.model_validate(f) for f in features]

    async def is_agent_feature_active(self, feature_name: str) -> bool:
        now = time.time()
        cached_local = _local_feature_cache.get(feature_name)
        if cached_local is not None:
            val, expiry = cached_local
            if now < expiry:
                return val

        cached = await self._redis_repo.get_isAgent_feature_active(feature_name)
        if cached is not None:
            _local_feature_cache[feature_name] = (cached, now + _LOCAL_FEATURE_CACHE_TTL)
            return cached

        is_active = False
        try:
            is_active = await self._feature_repo.is_agent_feature_active_by_name(feature_name)
            await self._redis_repo.set_isAgent_feature_active(feature_name, is_active)
        except FeatureNotFoundError:
            logger.error(f"the feature '{feature_name}' could not found ")
            raise
        except Exception as e:
            await self._redis_repo.set_isAgent_feature_active(feature_name, False)
            logger.error(f"Failed to check feature status for feature={feature_name}: {e}")

        _local_feature_cache[feature_name] = (is_active, now + _LOCAL_FEATURE_CACHE_TTL)
        return is_active
