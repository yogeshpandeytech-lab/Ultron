from datetime import datetime, date
import uuid
from sqlalchemy import BigInteger, String, Boolean, DateTime, ForeignKey, func, Integer, Date, UniqueConstraint, Index
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.dialects.mssql import DATETIMEOFFSET


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = {"schema": "chat"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, index=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), unique=True, index=True, nullable=True)
    unique_identity: Mapped[str] = mapped_column(
        String(255), 
        default=lambda: str(uuid.uuid4()), 
        nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, 
        server_default=func.sysutcdatetime(), 
        nullable=False
    )
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_guest: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    Password: Mapped[str] = mapped_column(String(255), nullable=False)  # Matches exact DB casing
    role: Mapped[int] = mapped_column(Integer, nullable=False, server_default="2")


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    __table_args__ = {"schema": "chat"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat.users.id"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), nullable=False, index=True)
    is_revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysutcdatetime(), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DATETIMEOFFSET(precision=7), nullable=True)


class Email(Base):
    __tablename__ = "emails"
    __table_args__ = {"schema": "client"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    email_text: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat.users.id"), nullable=False)
    email_to: Mapped[str] = mapped_column(String(255), nullable=False)
    email_from: Mapped[str] = mapped_column(String(255), nullable=False)
    is_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    email_status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    intent: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysutcdatetime(), nullable=False)
    created_by: Mapped[str] = mapped_column(String(50), nullable=False)


class Features(Base):
    __tablename__ = "features"
    __table_args__ = {"schema": "master"}

    feature_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    feature_name: Mapped[str] = mapped_column(String(255), nullable=False)
    user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("chat.users.id"),
        nullable=True,
        index=True,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.sysutcdatetime())
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Client(Base):
    __tablename__ = "detected_clients"
    __table_args__ = {"schema": "client"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact: Mapped[str | None] = mapped_column(String(500), nullable=True)
    requirement: Mapped[str | None] = mapped_column(String, nullable=True)  # NVARCHAR(MAX)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat.users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysutcdatetime(), nullable=False)


class ChatRole(Base):
    __tablename__ = "chat_roles"
    __table_args__ = {"schema": "master"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role_name: Mapped[str | None] = mapped_column("role_name", String(50), nullable=True)


class Chat(Base):
    __tablename__ = "user_bot_chat"
    __table_args__ = {"schema": "chat"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat.users.id"), nullable=False)
    sended_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysutcdatetime())
    msg: Mapped[str] = mapped_column(String, nullable=False)  # NVARCHAR(MAX)
    sender_chatRole_id: Mapped[int] = mapped_column(Integer, ForeignKey("master.chat_roles.id"), nullable=False)
    receiver_chatRole_id: Mapped[int] = mapped_column(Integer, ForeignKey("master.chat_roles.id"), nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class OwnerVault(Base):
    __tablename__ = "owner_vault"
    __table_args__ = {"schema": "chat"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat.users.id"), unique=True, nullable=False)
    salt: Mapped[str] = mapped_column(String(64), nullable=False)  # hex salt for passphrase KEK
    wrapped_dek: Mapped[str] = mapped_column(String(256), nullable=False)  # base64 ciphertext
    dek_nonce: Mapped[str] = mapped_column(String(64), nullable=False)  # base64 nonce/IV
    recovery_salt: Mapped[str] = mapped_column(String(64), nullable=False)  # hex salt for recovery KEK
    wrapped_dek_recovery: Mapped[str] = mapped_column(String(256), nullable=False)  # base64 ciphertext
    recovery_nonce: Mapped[str] = mapped_column(String(64), nullable=False)  # base64 nonce/IV
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.sysutcdatetime(), nullable=False)


class OwnerPrivacySettings(Base):
    __tablename__ = "owner_privacy_settings"
    __table_args__ = {"schema": "chat"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat.users.id"), unique=True, nullable=False)
    allowlist: Mapped[str] = mapped_column(String, nullable=False, default="[]")  # JSON list of strings
    denylist: Mapped[str] = mapped_column(String, nullable=False, default="[]")   # JSON list of strings
    updated_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysutcdatetime())


class OwnerPersona(Base):
    __tablename__ = "owner_persona"
    __table_args__ = {"schema": "chat"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat.users.id"), unique=True, nullable=False)
    persona_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    roast_level: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    opt_in_roast_2_3: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    primary_language: Mapped[str] = mapped_column(String(16), default="hinglish", server_default="'hinglish'", nullable=False)
    banter_while_working: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    owner_nickname: Mapped[str] = mapped_column(String(32), default="Boss", server_default="'Boss'", nullable=False)
    last_callback_turn: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysutcdatetime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysutcdatetime(), nullable=False)


class Contact(Base):
    __tablename__ = "contacts"
    __table_args__ = {"schema": "client"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat.users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    relationship: Mapped[str | None] = mapped_column(String(100), nullable=True)
    primary_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    notes_encrypted: Mapped[str | None] = mapped_column(String, nullable=True)
    last_contact_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysutcdatetime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysutcdatetime(), nullable=False)


class ContactDate(Base):
    __tablename__ = "contact_dates"
    __table_args__ = {"schema": "client"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    contact_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("client.contacts.id", ondelete="CASCADE"), nullable=False)
    date_type: Mapped[str] = mapped_column(String(32), nullable=False)  # birthday, anniversary, custom
    date_value: Mapped[date] = mapped_column(Date, nullable=False)
    label: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reminder_days_before: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysutcdatetime(), nullable=False)


class MemoryAuditLog(Base):
    __tablename__ = "memory_audit_logs"
    __table_args__ = {"schema": "client"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    action: Mapped[str] = mapped_column(String(16), nullable=False)  # READ, WRITE, DELETE
    entity: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysutcdatetime(), nullable=False)


class MultiDeviceConnection(Base):
    """
    Represents an authorized device connection (controller or target)
    in the multi-device sovereign network.
    """
    __tablename__ = "multi_device_connections"
    __table_args__ = (
        UniqueConstraint("user_id", "device_id", name="UQ_chat_multi_device_connections_user_device"),
        {"schema": "chat"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat.users.id", ondelete="CASCADE"), nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    device_name: Mapped[str] = mapped_column(String(255), nullable=False)
    platform: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)  # 'controller' | 'target'
    paired_connection_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("chat.multi_device_connections.id"), nullable=True)
    permissions: Mapped[str] = mapped_column(String, nullable=False, default='{"view_screen":false,"control":false,"files":false}')
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")  # 'pending' | 'active' | 'revoked' | 'expired'
    pairing_code_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    device_secret_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pairing_expires_at: Mapped[datetime | None] = mapped_column(DATETIMEOFFSET(precision=7), nullable=True)
    consent_granted_at: Mapped[datetime | None] = mapped_column(DATETIMEOFFSET(precision=7), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DATETIMEOFFSET(precision=7), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DATETIMEOFFSET(precision=7), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysdatetimeoffset(), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DATETIMEOFFSET(precision=7), nullable=True)


class DeviceActivityLog(Base):
    """
    Audit log capturing security-sensitive actions and permission events
    across connected multi-device endpoints. Audit logs survive device deletion.
    """
    __tablename__ = "device_activity_log"
    __table_args__ = {"schema": "chat"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    connection_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("chat.multi_device_connections.id", ondelete="SET NULL"), nullable=True, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat.users.id"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    risk: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str] = mapped_column(String, nullable=False)  # NVARCHAR(MAX)
    created_at: Mapped[datetime] = mapped_column(DATETIMEOFFSET(precision=7), server_default=func.sysdatetimeoffset(), nullable=False)

