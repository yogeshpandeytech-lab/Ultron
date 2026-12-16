import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tables import RefreshToken, User


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_email(self, email: str) -> User | None:
        # FIX: Changed .is_(False) to == False for MS SQL compatibility
        result = await self.session.execute(select(User).where(
            User.email == email.lower().strip(), 
            User.is_deleted == False 
        ))
        return result.scalars().first()

    async def get_by_id(self, user_id: int) -> User | None:
        # FIX: Changed .is_(False) to == False
        result = await self.session.execute(select(User).where(
            User.id == user_id, 
            User.is_deleted == False
        ))
        return result.scalars().first()

    async def create_user(self, *, email: str, password_hash: str, name: str | None = None,
                          is_guest: bool = False, role: int = 2) -> User:
        user = User(email=email.lower().strip(), Password=password_hash, name=name,
                  unique_identity=str(uuid.uuid4()), is_guest=is_guest, is_deleted=False, role=role)
        self.session.add(user)
        await self.session.flush()
        await self.session.refresh(user)
        return user

    async def list_users(self, *, include_deleted: bool = False) -> list[User]:
        query = select(User).order_by(User.created_at.desc())
        if not include_deleted:
            query = query.where(User.is_deleted == False)
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def set_guest_status(self, user: User, is_guest: bool) -> User:
        user.is_guest = is_guest
        await self.session.flush()
        return user

    async def commit_user_change(self) -> None:
        await self.session.commit()

    async def list_user_features(self, user_id: int) -> list[tuple[str, bool]]:
        from app.db.tables import Features

        result = await self.session.execute(
            select(Features.feature_name, Features.is_active).where(
                Features.user_id == user_id,
            )
        )
        return [(name, bool(active)) for name, active in result.all()]

    async def has_feature(self, user_id: int, feature_name: str) -> bool:
        from app.db.tables import Features

        # 1. Check user-specific feature setting
        result = await self.session.execute(
            select(Features.is_active).where(
                Features.user_id == user_id,
                Features.feature_name == feature_name,
            )
        )
        user_feat = result.scalar_one_or_none()
        if user_feat is not None:
            return bool(user_feat)

        # 2. Fall back to global setting (where user_id is None)
        result_global = await self.session.execute(
            select(Features.is_active).where(
                Features.user_id.is_(None),
                Features.feature_name == feature_name,
            )
        )
        global_feat = result_global.scalar_one_or_none()
        return bool(global_feat) if global_feat is not None else False

    async def set_feature(self, user_id: int, feature_name: str, is_active: bool) -> None:
        from app.db.tables import Features

        result = await self.session.execute(
            select(Features).where(
                Features.user_id == user_id,
                Features.feature_name == feature_name,
            )
        )
        feature = result.scalar_one_or_none()
        if feature is None:
            feature = Features(
                user_id=user_id,
                feature_name=feature_name,
                is_active=is_active,
            )
            self.session.add(feature)
        else:
            feature.is_active = is_active
        await self.session.flush()

    async def update_password_hash(self, user: User, password_hash: str) -> None:
        user.Password = password_hash
        await self.session.flush()

    async def save_refresh_token(self, *, jti: str, user_id: int, token_hash: str, expires_at: datetime) -> None:
        self.session.add(RefreshToken(id=jti, user_id=user_id, token_hash=token_hash,
                                      expires_at=expires_at, is_revoked=False))
        await self.session.flush()

    async def commit(self) -> None:
        """Persist auth changes before a token is returned to the client."""
        await self.session.commit()

    async def consume_refresh_token(self, *, jti: str, token_hash: str) -> RefreshToken | None:
        result = await self.session.execute(select(RefreshToken).where(RefreshToken.id == jti).with_for_update())
        record = result.scalars().first()
        if record is None or record.is_revoked or record.token_hash != token_hash:
            return None
        expires_at = record.expires_at.replace(tzinfo=timezone.utc) if record.expires_at.tzinfo is None else record.expires_at
        if expires_at <= datetime.now(timezone.utc):
            return None
        record.is_revoked = True
        record.revoked_at = datetime.now(timezone.utc)
        await self.session.flush()
        return record

    async def revoke_refresh_token(self, *, jti: str, user_id: int) -> bool:
        result = await self.session.execute(select(RefreshToken).where(
            RefreshToken.id == jti, RefreshToken.user_id == user_id).with_for_update())
        record = result.scalars().first()
        if record is None or record.is_revoked:
            return False
        record.is_revoked = True
        record.revoked_at = datetime.now(timezone.utc)
        await self.session.flush()
        return True

    async def revoke_all_refresh_tokens_for_user(self, user_id: int) -> None:
        result = await self.session.execute(
            select(RefreshToken).where(
                RefreshToken.user_id == user_id,
                RefreshToken.is_revoked == False
            )
        )
        now = datetime.now(timezone.utc)
        for token in result.scalars().all():
            token.is_revoked = True
            token.revoked_at = now
        await self.session.flush()
