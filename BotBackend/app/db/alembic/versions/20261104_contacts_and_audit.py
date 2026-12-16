"""add client.contacts, client.contact_dates, and client.memory_audit_logs

Revision ID: 20261104_contacts_and_audit
Revises: 20261102_owner_persona
"""
from alembic import op
import sqlalchemy as sa

revision = "20261104_contacts_and_audit"
down_revision = "20261102_owner_persona"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. client.contacts
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'client.contacts') AND type in (N'U'))
    CREATE TABLE client.contacts (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        user_id BIGINT NOT NULL FOREIGN KEY REFERENCES chat.users(id) ON DELETE CASCADE,
        name NVARCHAR(255) NOT NULL,
        relationship NVARCHAR(100) NULL,
        primary_email NVARCHAR(255) NULL,
        phone NVARCHAR(50) NULL,
        notes_encrypted NVARCHAR(MAX) NULL,
        last_contact_date DATE NULL,
        created_at DATETIMEOFFSET NOT NULL DEFAULT GETUTCDATE(),
        updated_at DATETIMEOFFSET NOT NULL DEFAULT GETUTCDATE()
    )
    """)

    # 2. client.contact_dates
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'client.contact_dates') AND type in (N'U'))
    CREATE TABLE client.contact_dates (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        contact_id BIGINT NOT NULL FOREIGN KEY REFERENCES client.contacts(id) ON DELETE CASCADE,
        date_type NVARCHAR(32) NOT NULL CHECK (date_type IN ('birthday', 'anniversary', 'custom')),
        date_value DATE NOT NULL,
        label NVARCHAR(100) NULL,
        reminder_days_before INT NOT NULL DEFAULT 0,
        created_at DATETIMEOFFSET NOT NULL DEFAULT GETUTCDATE()
    )
    """)

    # 3. client.memory_audit_logs
    op.execute("""
    IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'client.memory_audit_logs') AND type in (N'U'))
    CREATE TABLE client.memory_audit_logs (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        action NVARCHAR(16) NOT NULL CHECK (action IN ('READ', 'WRITE', 'DELETE')),
        entity NVARCHAR(64) NOT NULL,
        entity_id NVARCHAR(64) NOT NULL,
        timestamp DATETIMEOFFSET NOT NULL DEFAULT GETUTCDATE()
    )
    """)


def downgrade() -> None:
    op.execute("IF OBJECT_ID(N'client.contact_dates') IS NOT NULL DROP TABLE client.contact_dates")
    op.execute("IF OBJECT_ID(N'client.contacts') IS NOT NULL DROP TABLE client.contacts")
    op.execute("IF OBJECT_ID(N'client.memory_audit_logs') IS NOT NULL DROP TABLE client.memory_audit_logs")

