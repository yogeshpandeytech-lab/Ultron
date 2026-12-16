import logging
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc, func
from app.db.tables import Client
from datetime import datetime, timedelta
from sqlalchemy import text
from app.core.exceptions import MSSQLError, ClientNotFoundError
logger = logging.getLogger(__name__)

CONTACT_MAX_LEN = 500
NAME_MAX_LEN = 255


class ClientRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def save_client(
        self,
        user_id: int,
        name: str | None = None,
        contact: str | None = None,
        requirement: str | None = None,
    ) -> Client:
        try:
            if name and len(name) > NAME_MAX_LEN:
                logger.warning(f"Client name truncated for user_id={user_id} (len={len(name)})")
                name = name[:NAME_MAX_LEN]

            if contact and len(contact) > CONTACT_MAX_LEN:
                logger.warning(f"Client contact truncated for user_id={user_id} (len={len(contact)})")
                contact = contact[:CONTACT_MAX_LEN]

            client = Client(
                user_id=user_id,
                name=name,
                contact=contact,
                requirement=requirement,
            )
            self.session.add(client)
            await self.session.flush()
            await self.session.refresh(client)
            return client
        except Exception as e:
            logger.error(f"Failed to save client for user_id={user_id}: {e}")
            await self.session.rollback()
            raise MSSQLError() from e

    async def get_client_by_id(self, client_id: int) -> Client | None:
        try:
            result = await self.session.execute(select(Client).where(Client.id == client_id))
            return result.scalar_one_or_none()
        except Exception as e:
            logger.error(f"Failed to fetch client id={client_id}: {e}")
            await self.session.rollback()
            raise MSSQLError() from e

    async def get_clients_by_user(self, user_id: int) -> list[Client]:
        try:
            result = await self.session.execute(select(Client).where(Client.user_id == user_id))
            return list(result.scalars().all())
        except Exception as e:
            logger.error(f"Failed to fetch clients for user_id={user_id}: {e}")
            await self.session.rollback()
            raise MSSQLError() from e

    async def get_all_clients(self, limit: int = 10, offset: int = 0) -> list[Client]:
        try:
            result = await self.session.execute(
                select(Client).order_by(desc(Client.created_at)).limit(limit).offset(offset)
            )
            return list(result.scalars().all())
        except Exception as e:
            logger.error(f"Failed to fetch clients (limit={limit}, offset={offset}): {e}")
            await self.session.rollback()
            raise MSSQLError() from e

    async def count_all_clients(self) -> int:
        try:
            result = await self.session.execute(select(func.count(Client.id)))
            return result.scalar_one()
        except Exception as e:
            logger.error(f"Failed to count clients: {e}")
            await self.session.rollback()
            raise MSSQLError() from e
        

    async def get_client_by_user_id_near_created_at(
        self, user_id: int, created_at: datetime, window_minutes: int = 5
    ) -> Client:
        lower = created_at - timedelta(minutes=window_minutes)
        upper = created_at + timedelta(minutes=window_minutes)
        diff_seconds = func.abs(func.datediff(text("second"), Client.created_at, created_at))

        try:
            result = await self.session.execute(
                select(Client)
                .where(
                    Client.user_id == user_id,
                    Client.created_at.between(lower, upper),
                )
                .order_by(diff_seconds.asc())
            )
            client = result.scalars().first()
        except Exception as e:
            logger.error(f"Failed to fetch client for user_id={user_id} near created_at={created_at}: {e}")
            await self.session.rollback()
            raise MSSQLError() from e

        if client is None:
            raise ClientNotFoundError(
                details={
                    "user_id": user_id,
                    "created_at": created_at.isoformat(),
                    "window_minutes": window_minutes,
                }
            )
        return client