"""add missing created_at and status_changed_at columns to master.features

Revision ID: 20261215_fix_features_columns
Revises: 20261213_owner_privacy_settings
"""

from alembic import op


revision = "20261215_fix_features_columns"
down_revision = "20261213_owner_privacy_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    IF OBJECT_ID(N'master.features', N'U') IS NOT NULL
    BEGIN
        IF COL_LENGTH(N'master.features', N'created_at') IS NULL
            ALTER TABLE master.features ADD created_at DATETIME2 NOT NULL CONSTRAINT DF_master_features_created_at DEFAULT SYSUTCDATETIME();
        IF COL_LENGTH(N'master.features', N'status_changed_at') IS NULL
            ALTER TABLE master.features ADD status_changed_at DATETIME2 NULL;
    END
    """)


def downgrade() -> None:
    op.execute("""
    IF OBJECT_ID(N'master.features', N'U') IS NOT NULL
    BEGIN
        IF COL_LENGTH(N'master.features', N'status_changed_at') IS NOT NULL
            ALTER TABLE master.features DROP COLUMN status_changed_at;
        IF OBJECT_ID(N'master.features', N'U') IS NOT NULL AND COL_LENGTH(N'master.features', N'created_at') IS NOT NULL
        BEGIN
            DECLARE @df NVARCHAR(256);
            SELECT @df = dc.name FROM sys.default_constraints dc
            JOIN sys.columns c ON dc.parent_object_id = c.object_id AND dc.parent_column_id = c.column_id
            WHERE dc.parent_object_id = OBJECT_ID(N'master.features') AND c.name = N'created_at';
            IF @df IS NOT NULL EXEC('ALTER TABLE master.features DROP CONSTRAINT [' + @df + ']');
            ALTER TABLE master.features DROP COLUMN created_at;
        END
    END
    """)
