import logging
from datetime import date, datetime, timedelta

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tables import Chat
from app.core.exceptions import MSSQLError

logger = logging.getLogger(__name__)


class ChatRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def save_chat_turn(
        self,
        user_id: int,
        user_message: str,
        assistant_message: str,
    ) -> tuple[Chat, Chat]:
        """Persists a complete turn (user prompt and bot reply) into user_bot_chat table.
        NOTE ON ROLE IDS:
        The master.chat_roles labels (1 user, 2 bot, 3 system) do NOT match how the code
        uses them (2 = user turn, 3 = assistant turn; legacy rows in historical data: 1 = user, 2 = bot).
        Existing database data is preserved without modification.
        """
        try:
            user_chat = Chat(
                user_id=user_id,
                msg=user_message,
                sender_chatRole_id=2,  # 2 = User
                receiver_chatRole_id=3,  # 3 = Assistant/Bot
            )
            bot_chat = Chat(
                user_id=user_id,
                msg=assistant_message,
                sender_chatRole_id=3,  # 3 = Assistant/Bot
                receiver_chatRole_id=2,  # 2 = User
            )
            self.session.add(user_chat)
            self.session.add(bot_chat)
            await self.session.commit()
            return user_chat, bot_chat
        except Exception as e:
            logger.error(f"Failed to persist chat turn for user_id={user_id}: {e}")
            await self.session.rollback()
            raise MSSQLError(details={"reason": str(e)}) from e

    async def get_user_chat_history(
        self,
        user_id: int,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Chat], int]:
        """Fetches paginated chat history for a user, ordered from oldest to newest for chronological display."""
        base_filters = (
            Chat.user_id == user_id,
            Chat.is_deleted == False,  # noqa: E712
        )

        try:
            total = (
                await self.session.execute(
                    select(func.count(Chat.id)).where(*base_filters)
                )
            ).scalar_one()

            # Query descending so offset gets latest historical pages, then sort ascending for UI
            result = await self.session.execute(
                select(Chat)
                .where(*base_filters)
                .order_by(Chat.sended_at.desc(), Chat.id.desc())
                .limit(limit)
                .offset(offset)
            )

            # Return in chronological order
            chats = list(reversed(result.scalars().all()))
            return chats, total

        except Exception as e:
            logger.error(f"Failed to fetch user chat history for user_id={user_id}: {e}")
            await self.session.rollback()
            raise MSSQLError(details={"reason": str(e)}) from e

    async def get_by_user_id_and_date_range(
        self,
        user_id: int,
        from_date: date,
        to_date: date,
        limit: int,
        offset: int,
    ) -> tuple[list[Chat], int]:

        start = datetime.combine(
            from_date,
            datetime.min.time(),
        )

        end = datetime.combine(
            to_date,
            datetime.min.time(),
        ) + timedelta(days=1)

        base_filters = (
            Chat.user_id == user_id,
            Chat.sended_at >= start,
            Chat.sended_at < end,
            Chat.is_deleted == False,  # noqa: E712
        )

        try:
            total = (
                await self.session.execute(
                    select(func.count(Chat.id)).where(*base_filters)
                )
            ).scalar_one()

            result = await self.session.execute(
                select(Chat)
                .where(*base_filters)
                .order_by(Chat.sended_at.asc())
                .limit(limit)
                .offset(offset)
            )

            return list(result.scalars().all()), total

        except Exception as e:
            logger.error(
                f"Failed to fetch chat for user_id={user_id}, "
                f"range={from_date}..{to_date}: {e}"
            )

            await self.session.rollback()

            raise MSSQLError(details={"reason": str(e)}) from e
