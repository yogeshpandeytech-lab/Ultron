"""add chat.owner_persona table

Revision ID: 20261102_owner_persona
Revises: 20261101_init_personal_schemas_and_tables
"""
from alembic import op
import sqlalchemy as sa

revision = "20261102_owner_persona"
down_revision = "20261101_init_personal_schemas_and_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'chat.owner_persona') AND type in (N'U'))
    CREATE TABLE chat.owner_persona (
        id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        owner_id BIGINT NOT NULL UNIQUE FOREIGN KEY REFERENCES chat.users(id) ON DELETE CASCADE,
        persona_enabled BIT NOT NULL DEFAULT 1,
        roast_level INT NOT NULL DEFAULT 1 CHECK (roast_level BETWEEN 0 AND 3),
        opt_in_roast_2_3 BIT NOT NULL DEFAULT 0,
        primary_language NVARCHAR(16) NOT NULL DEFAULT 'hinglish',
        banter_while_working BIT NOT NULL DEFAULT 1,
        owner_nickname NVARCHAR(32) NOT NULL DEFAULT 'Boss',
        last_callback_turn INT NOT NULL DEFAULT 0,
        created_at DATETIMEOFFSET NOT NULL DEFAULT GETUTCDATE(),
        updated_at DATETIMEOFFSET NOT NULL DEFAULT GETUTCDATE()
    )
    """)


def downgrade() -> None:
    op.execute("IF OBJECT_ID(N'chat.owner_persona') IS NOT NULL DROP TABLE chat.owner_persona")
