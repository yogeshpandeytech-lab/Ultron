"""init personal schemas, tables, and owner vault

Revision ID: 20261101_init_personal_schemas_and_tables
Revises: 20260923_roles_guest_user_features
"""
from alembic import op
import sqlalchemy as sa

revision = "20261101_init_personal_schemas_and_tables"
down_revision = "20260923_roles_guest_user_features"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. chat.owner_vault
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'chat.owner_vault') AND type in (N'U'))
    CREATE TABLE chat.owner_vault (
        id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        user_id BIGINT NOT NULL UNIQUE FOREIGN KEY REFERENCES chat.users(id),
        salt NVARCHAR(64) NOT NULL,
        wrapped_dek NVARCHAR(256) NOT NULL,
        dek_nonce NVARCHAR(64) NOT NULL,
        recovery_salt NVARCHAR(64) NOT NULL,
        wrapped_dek_recovery NVARCHAR(256) NOT NULL,
        recovery_nonce NVARCHAR(64) NOT NULL,
        created_at DATETIME NOT NULL DEFAULT GETUTCDATE()
    )
    """)

    # 2. chat.refresh_tokens
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'chat.refresh_tokens') AND type in (N'U'))
    CREATE TABLE chat.refresh_tokens (
        id NVARCHAR(64) NOT NULL PRIMARY KEY,
        user_id BIGINT NOT NULL FOREIGN KEY REFERENCES chat.users(id),
        token_hash NVARCHAR(64) NOT NULL,
        expires_at DATETIMEOFFSET NOT NULL,
        is_revoked BIT NOT NULL DEFAULT 0,
        created_at DATETIMEOFFSET NOT NULL DEFAULT GETUTCDATE(),
        revoked_at DATETIMEOFFSET NULL
    )
    """)

    # 3. master.chat_roles
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'master.chat_roles') AND type in (N'U'))
    BEGIN
        CREATE TABLE master.chat_roles (
            id INT NOT NULL PRIMARY KEY,
            role_name NVARCHAR(50) NULL
        );
        INSERT INTO master.chat_roles (id, role_name) VALUES (1, 'user'), (2, 'bot'), (3, 'system');
    END
    """)

    # 4. chat.user_bot_chat
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'chat.user_bot_chat') AND type in (N'U'))
    CREATE TABLE chat.user_bot_chat (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        user_id BIGINT NOT NULL FOREIGN KEY REFERENCES chat.users(id),
        sended_at DATETIMEOFFSET NOT NULL DEFAULT GETUTCDATE(),
        msg NVARCHAR(MAX) NOT NULL,
        sender_chatRole_id INT NOT NULL FOREIGN KEY REFERENCES master.chat_roles(id),
        receiver_chatRole_id INT NOT NULL FOREIGN KEY REFERENCES master.chat_roles(id),
        is_deleted BIT NOT NULL DEFAULT 0
    )
    """)

    # 5. client.emails
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'client.emails') AND type in (N'U'))
    CREATE TABLE client.emails (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        email_text NVARCHAR(MAX) NOT NULL,
        user_id BIGINT NOT NULL FOREIGN KEY REFERENCES chat.users(id),
        email_to NVARCHAR(255) NOT NULL,
        email_from NVARCHAR(255) NOT NULL,
        is_review BIT NOT NULL DEFAULT 0,
        email_status NVARCHAR(20) NOT NULL DEFAULT 'pending',
        intent NVARCHAR(100) NULL,
        created_at DATETIMEOFFSET NOT NULL DEFAULT GETUTCDATE(),
        created_by NVARCHAR(50) NOT NULL
    )
    """)

    # 6. client.detected_clients
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'client.detected_clients') AND type in (N'U'))
    CREATE TABLE client.detected_clients (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        name NVARCHAR(255) NULL,
        contact NVARCHAR(500) NULL,
        requirement NVARCHAR(MAX) NULL,
        user_id BIGINT NOT NULL FOREIGN KEY REFERENCES chat.users(id),
        created_at DATETIMEOFFSET NOT NULL DEFAULT GETUTCDATE()
    )
    """)


def downgrade() -> None:
    op.execute("IF OBJECT_ID(N'client.detected_clients') IS NOT NULL DROP TABLE client.detected_clients")
    op.execute("IF OBJECT_ID(N'client.emails') IS NOT NULL DROP TABLE client.emails")
    op.execute("IF OBJECT_ID(N'chat.user_bot_chat') IS NOT NULL DROP TABLE chat.user_bot_chat")
    op.execute("IF OBJECT_ID(N'master.chat_roles') IS NOT NULL DROP TABLE master.chat_roles")
    op.execute("IF OBJECT_ID(N'chat.refresh_tokens') IS NOT NULL DROP TABLE chat.refresh_tokens")
    op.execute("IF OBJECT_ID(N'chat.owner_vault') IS NOT NULL DROP TABLE chat.owner_vault")

