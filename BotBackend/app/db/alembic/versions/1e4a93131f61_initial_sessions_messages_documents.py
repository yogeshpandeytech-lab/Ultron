"""initial: schemas, users, features, sessions, messages, documents

Revision ID: 1e4a93131f61
Revises: 
Create Date: 2026-07-22 04:56:43.464849
"""
from alembic import op
import sqlalchemy as sa


revision = '1e4a93131f61'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Ensure alembic_version column is VARCHAR(64) to avoid truncation on longer revision names
    op.execute("IF EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'dbo.alembic_version')) ALTER TABLE dbo.alembic_version ALTER COLUMN version_num VARCHAR(64) NOT NULL")

    # Ensure schemas exist for SQL Server
    op.execute("IF NOT EXISTS (SELECT * FROM sys.schemas WHERE name = 'chat') EXEC('CREATE SCHEMA chat')")
    op.execute("IF NOT EXISTS (SELECT * FROM sys.schemas WHERE name = 'client') EXEC('CREATE SCHEMA client')")
    op.execute("IF NOT EXISTS (SELECT * FROM sys.schemas WHERE name = 'master') EXEC('CREATE SCHEMA master')")

    # Base users table in chat schema
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'chat.users') AND type in (N'U'))
    CREATE TABLE chat.users (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        name NVARCHAR(255) NULL,
        email NVARCHAR(255) NOT NULL UNIQUE,
        unique_identity NVARCHAR(255) NOT NULL,
        created_at DATETIME NOT NULL DEFAULT GETUTCDATE(),
        is_deleted BIT NOT NULL DEFAULT 0,
        is_guest BIT NOT NULL DEFAULT 0,
        Password NVARCHAR(255) NOT NULL,
        role NVARCHAR(32) NOT NULL DEFAULT '2'
    )
    """)

    # Base features table in master schema
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'master.features') AND type in (N'U'))
    CREATE TABLE master.features (
        feature_id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        feature_name NVARCHAR(255) NOT NULL,
        user_id BIGINT NULL,
        is_active BIT NOT NULL DEFAULT 1
    )
    """)

    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'dbo.chat_sessions') AND type in (N'U'))
    CREATE TABLE dbo.chat_sessions (
        id NVARCHAR(32) NOT NULL PRIMARY KEY,
        workspace_id NVARCHAR(64) NOT NULL,
        user_id NVARCHAR(64) NOT NULL,
        tokens_used INT NOT NULL,
        created_at DATETIMEOFFSET NOT NULL
    )
    """)

    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'dbo.documents') AND type in (N'U'))
    CREATE TABLE dbo.documents (
        id NVARCHAR(32) NOT NULL PRIMARY KEY,
        workspace_id NVARCHAR(64) NOT NULL,
        name NVARCHAR(255) NOT NULL,
        state NVARCHAR(16) NOT NULL,
        chunk_count INT NOT NULL,
        created_at DATETIMEOFFSET NOT NULL
    )
    """)

    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'dbo.chat_messages') AND type in (N'U'))
    CREATE TABLE dbo.chat_messages (
        id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        session_id NVARCHAR(32) NOT NULL FOREIGN KEY REFERENCES dbo.chat_sessions(id),
        seq INT NOT NULL,
        role NVARCHAR(16) NOT NULL,
        content NVARCHAR(MAX) NOT NULL,
        citations NVARCHAR(MAX) NOT NULL DEFAULT '[]',
        tokens INT NOT NULL,
        created_at DATETIMEOFFSET NOT NULL
    )
    """)


def downgrade() -> None:
    op.execute("IF OBJECT_ID(N'dbo.chat_messages') IS NOT NULL DROP TABLE dbo.chat_messages")
    op.execute("IF OBJECT_ID(N'dbo.documents') IS NOT NULL DROP TABLE dbo.documents")
    op.execute("IF OBJECT_ID(N'dbo.chat_sessions') IS NOT NULL DROP TABLE dbo.chat_sessions")
    op.execute("IF OBJECT_ID(N'master.features') IS NOT NULL DROP TABLE master.features")
    op.execute("IF OBJECT_ID(N'chat.users') IS NOT NULL DROP TABLE chat.users")
