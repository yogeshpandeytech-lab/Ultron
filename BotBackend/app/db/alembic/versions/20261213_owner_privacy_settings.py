"""add chat.owner_privacy_settings table

Revision ID: 20261213_owner_privacy_settings
Revises: 20261105_multi_device_connections
"""

from alembic import op


revision = "20261213_owner_privacy_settings"
down_revision = "20261105_multi_device_connections"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'chat.owner_privacy_settings') AND type in (N'U'))
    CREATE TABLE chat.owner_privacy_settings (
        id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        user_id BIGINT NOT NULL UNIQUE FOREIGN KEY REFERENCES chat.users(id) ON DELETE CASCADE,
        allowlist NVARCHAR(MAX) NOT NULL DEFAULT '[]',
        denylist NVARCHAR(MAX) NOT NULL DEFAULT '[]',
        updated_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET()
    )
    """)


def downgrade() -> None:
    op.execute("IF OBJECT_ID(N'chat.owner_privacy_settings') IS NOT NULL DROP TABLE chat.owner_privacy_settings")
