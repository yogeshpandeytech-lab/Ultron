# app/repository/sql/email_repo.py
import logging
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc, func
from app.db.tables import Email
from app.core.exceptions import MSSQLError

logger = logging.getLogger(__name__)


class EmailRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def save_email(
        self,
        email_text: str,
        user_id: int,
        email_to: str,
        email_from: str,
        is_review: bool = False,
        intent: str | None = None,
        created_by: str = "system",
        email_status: str = "pending",
    ) -> Email:
        try:
            email = Email(
                email_text=email_text,
                user_id=user_id,
                email_to=email_to,
                email_from=email_from,
                is_review=is_review,
                intent=intent,
                created_by=created_by,
                email_status=email_status,
            )
            self.session.add(email)
            await self.session.flush()
            await self.session.refresh(email)
            return email
        except Exception as e:
            logger.error(f"Failed to save email: {e}")
            await self.session.rollback()
            raise MSSQLError() from e

    async def get_email_by_id(self, email_id: int) -> Email | None:
        try:
            result = await self.session.execute(select(Email).where(Email.id == email_id))
            return result.scalar_one_or_none()
        except Exception as e:
            logger.error(f"Failed to fetch email id={email_id}: {e}")
            await self.session.rollback()
            raise MSSQLError() from e

    async def get_emails_by_user(self, user_id: int) -> list[Email]:
        try:
            result = await self.session.execute(select(Email).where(Email.user_id == user_id))
            return list(result.scalars().all())
        except Exception as e:
            logger.error(f"Failed to fetch emails for user_id={user_id}: {e}")
            await self.session.rollback()
            raise MSSQLError() from e

    async def get_all_emails(self, limit: int = 10, offset: int = 0) -> list[Email]:
        try:
            result = await self.session.execute(
                select(Email).order_by(desc(Email.created_at)).limit(limit).offset(offset)
            )
            return list(result.scalars().all())
        except Exception as e:
            logger.error(f"Failed to fetch emails (limit={limit}, offset={offset}): {e}")
            await self.session.rollback()
            raise MSSQLError() from e

    async def count_all_emails(self) -> int:
        try:
            result = await self.session.execute(select(func.count(Email.id)))
            return result.scalar_one()
        except Exception as e:
            logger.error(f"Failed to count emails: {e}")
            await self.session.rollback()
            raise MSSQLError() from e

    async def update_status(self, email_id: int, status: str) -> None:
        try:
            email = await self.get_email_by_id(email_id)
            if email:
                email.email_status = status
                await self.session.flush()
        except Exception as e:
            logger.error(f"Failed to update status for email_id={email_id}: {e}")
            await self.session.rollback()
            raise MSSQLError() from e


    async def mark_reviewed(self, email_id: int) -> tuple[Email | None, bool]:
        """
        Returns (email, was_already_reviewed).
        email is None if not found.
        """
        try:
            email = await self.get_email_by_id(email_id)
            if email is None:
                return None, False

            if email.is_review:
                return email, True  # already reviewed, nothing to do

            email.is_review = True
            await self.session.flush()
            await self.session.refresh(email)
            return email, False  # just marked

        except Exception as e:
            logger.error(f"Failed to mark email_id={email_id} as reviewed: {e}")
            raise MSSQLError() from e