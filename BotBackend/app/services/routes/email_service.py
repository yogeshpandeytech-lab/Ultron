"""Read/query service for the client.emails audit table.

Unrelated to EmailService (which sends emails).
This service only reads/updates email records in the database.
"""

import logging

from app.core.exceptions import EmailNotFoundError
from app.db.tables import Email
from app.repository.sql.email_repo import EmailRepository

logger = logging.getLogger(__name__)


class EmailRecordService:

    def __init__(self, email_repo: EmailRepository) -> None:
        self._email_repo = email_repo

    async def get_emails(
        self,
        limit: int = 10,
        offset: int = 0,
    ) -> tuple[list[Email], int]:
        try:
            emails = await self._email_repo.get_all_emails(
                limit=limit,
                offset=offset,
            )

            total = await self._email_repo.count_all_emails()

            return emails, total

        except Exception as e:
            logger.error(f"Failed to list emails: {e}")
            raise

    async def mark_email_reviewed(
        self,
        email_id: int,
    ) -> tuple[Email, bool]:

        email, already_reviewed = await self._email_repo.mark_reviewed(
            email_id=email_id
        )

        if email is None:
            raise EmailNotFoundError(
                f"Email with id {email_id} not found"
            )

        return email, already_reviewed