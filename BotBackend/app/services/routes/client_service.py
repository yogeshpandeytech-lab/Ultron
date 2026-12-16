from datetime import datetime
from app.repository.sql.client_repo import ClientRepository
from app.schemas.client import ClientDetail
from app.core.exceptions import ClientNotFoundError, MSSQLError
import logging
logger = logging.getLogger(__name__)


class ClientService:
    def __init__(self, client_repository:ClientRepository) -> None:
        self._client_repo = client_repository

    async def get_client_by_user_id_near_created_at(
        self, user_id: int, created_at: datetime, window_minutes: int = 5
    ) -> ClientDetail:
        try:
            client = await self._client_repo.get_client_by_user_id_near_created_at(
                user_id=user_id, created_at=created_at, window_minutes=window_minutes
            )
        except ClientNotFoundError:
            logger.error(
                f"No client found for user_id={user_id} near created_at={created_at} "
                f"(±{window_minutes} min)"
            )
            raise
        except Exception as e:
            raise MSSQLError(details={"reason": str(e)}) from e
        return ClientDetail.model_validate(client)