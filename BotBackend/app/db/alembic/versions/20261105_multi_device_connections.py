"""add chat.multi_device_connections and chat.device_activity_log

Revision ID: 20261105_multi_device_connections
Revises: 20261104_contacts_and_audit
Create Date: 2026-11-20
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "20261105_multi_device_connections"
down_revision = "20261104_contacts_and_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. chat.multi_device_connections table
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'chat.multi_device_connections') AND type in (N'U'))
    CREATE TABLE chat.multi_device_connections (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        user_id BIGINT NOT NULL FOREIGN KEY REFERENCES chat.users(id) ON DELETE CASCADE,
        device_id NVARCHAR(128) NOT NULL,
        device_name NVARCHAR(255) NOT NULL,
        platform NVARCHAR(64) NOT NULL,
        role NVARCHAR(32) NOT NULL CHECK (role IN ('controller', 'target')),
        paired_connection_id BIGINT NULL FOREIGN KEY REFERENCES chat.multi_device_connections(id),
        permissions NVARCHAR(MAX) NOT NULL DEFAULT '{"view_screen"\\:false,"control"\\:false,"files"\\:false}',
        status NVARCHAR(32) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'active', 'revoked', 'expired')),
        pairing_code_hash NVARCHAR(64) NULL,
        device_secret_hash NVARCHAR(64) NULL,
        pairing_expires_at DATETIMEOFFSET NULL,
        consent_granted_at DATETIMEOFFSET NULL,
        expires_at DATETIMEOFFSET NULL,
        last_seen_at DATETIMEOFFSET NULL,
        created_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        revoked_at DATETIMEOFFSET NULL
    )
    """)

    # Indexes on chat.multi_device_connections
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'UQ_chat_multi_device_connections_user_device' AND object_id = OBJECT_ID(N'chat.multi_device_connections'))
    CREATE UNIQUE INDEX UQ_chat_multi_device_connections_user_device ON chat.multi_device_connections(user_id, device_id)
    """)

    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_chat_multi_device_connections_user_id' AND object_id = OBJECT_ID(N'chat.multi_device_connections'))
    CREATE INDEX IX_chat_multi_device_connections_user_id ON chat.multi_device_connections(user_id)
    """)

    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_chat_multi_device_connections_device_id' AND object_id = OBJECT_ID(N'chat.multi_device_connections'))
    CREATE INDEX IX_chat_multi_device_connections_device_id ON chat.multi_device_connections(device_id)
    """)

    # Filtered index on pairing_code_hash
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_chat_multi_device_connections_pairing_code_hash' AND object_id = OBJECT_ID(N'chat.multi_device_connections'))
    CREATE INDEX IX_chat_multi_device_connections_pairing_code_hash ON chat.multi_device_connections(pairing_code_hash) WHERE pairing_code_hash IS NOT NULL
    """)

    # 2. chat.device_activity_log table (audit logs survive device deletion via ON DELETE SET NULL)
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'chat.device_activity_log') AND type in (N'U'))
    CREATE TABLE chat.device_activity_log (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        connection_id BIGINT NULL FOREIGN KEY REFERENCES chat.multi_device_connections(id) ON DELETE SET NULL,
        user_id BIGINT NOT NULL FOREIGN KEY REFERENCES chat.users(id),
        action NVARCHAR(64) NOT NULL,
        risk NVARCHAR(32) NOT NULL,
        detail NVARCHAR(MAX) NOT NULL,
        created_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET()
    )
    """)

    # Indexes on chat.device_activity_log
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_chat_device_activity_log_connection_id' AND object_id = OBJECT_ID(N'chat.device_activity_log'))
    CREATE INDEX IX_chat_device_activity_log_connection_id ON chat.device_activity_log(connection_id)
    """)

    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_chat_device_activity_log_user_id' AND object_id = OBJECT_ID(N'chat.device_activity_log'))
    CREATE INDEX IX_chat_device_activity_log_user_id ON chat.device_activity_log(user_id)
    """)


def downgrade() -> None:
    op.execute("IF OBJECT_ID(N'chat.device_activity_log') IS NOT NULL DROP TABLE chat.device_activity_log")
    op.execute("IF OBJECT_ID(N'chat.multi_device_connections') IS NOT NULL DROP TABLE chat.multi_device_connections")
