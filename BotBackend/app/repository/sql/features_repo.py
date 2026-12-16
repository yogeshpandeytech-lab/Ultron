# app/repository/sql/features_repository.py
import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tables import Features
from app.core.exceptions import FeatureNotFoundError

logger = logging.getLogger(__name__)


class FeaturesRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, feature_id: int) -> Features:
        try:
            result = await self._session.execute(
                select(Features).where(Features.feature_id == feature_id)
            )
        except Exception:
            await self._session.rollback()
            raise

        feature = result.scalar_one_or_none()
        if feature is None:
            raise FeatureNotFoundError(details={"feature_id": feature_id})
        return feature

    async def set_active_by_id(self, feature_id: int, is_active: bool) -> Features:
        try:
            feature = await self.get_by_id(feature_id)
            feature.is_active = is_active
            feature.status_changed_at = datetime.now(timezone.utc)
            await self._session.flush()
            return feature
        except FeatureNotFoundError:
            raise
        except Exception:
            await self._session.rollback()
            raise

    async def is_agent_feature_active_by_name(self, feature_name: str) -> bool:
        try:
            result = await self._session.execute(
                select(Features.is_active).where(Features.feature_name == feature_name)
            )
        except Exception:
            await self._session.rollback()
            raise

        is_active = result.scalar_one_or_none()
        if is_active is None:
            raise FeatureNotFoundError(details={"feature_name": feature_name})
        return is_active

    async def list_all(self) -> list[Features]:
        try:
            result = await self._session.execute(select(Features))
            return list(result.scalars().all())
        except Exception:
            await self._session.rollback()
            raise

    # async def get_Feature_name_by_id(self, feature_id: int) -> str:
    #     result = await self._session.execute(
    #         select(Features.feature_name).where(Features.feature_id == feature_id)
    #     )
    #     feature_name = result.scalar_one_or_none()
    #
    #     if feature_name is None:
    #         raise FeatureNotFoundError(details={"feature_id": feature_id})
    #     return feature_name