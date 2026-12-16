"""Normalize roles and add per-user feature permissions.

Revision ID: 20260923_roles_guest_user_features
Revises: 1e4a93131f61
"""
from alembic import op
import sqlalchemy as sa

revision = "20260923_roles_guest_user_features"
down_revision = "1e4a93131f61"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Canonical database role values: 2=user, 4=admin. Legacy superadmins
    # are intentionally downgraded to admin because that role no longer exists.
    op.execute(
        "UPDATE chat.users SET role = '2' WHERE role IN ('2', 'user', 'Us')"
    )
    op.execute(
        "UPDATE chat.users SET role = '4' WHERE role IN ('4', 'admin', 'Ad', 'superadmin', 'sAd')"
    )

    # Drop existing default constraint on role column before altering type in SQL Server
    op.execute(
        "DECLARE @defName NVARCHAR(256); "
        "SELECT @defName = dc.name "
        "FROM sys.default_constraints dc "
        "JOIN sys.columns c ON dc.parent_object_id = c.object_id AND dc.parent_column_id = c.column_id "
        "WHERE dc.parent_object_id = OBJECT_ID('chat.users') AND c.name = 'role'; "
        "IF @defName IS NOT NULL EXEC('ALTER TABLE chat.users DROP CONSTRAINT [' + @defName + ']');"
    )

    op.alter_column(
        "users",
        "role",
        schema="chat",
        existing_type=sa.String(length=32),
        type_=sa.Integer(),
        existing_nullable=False,
        server_default="2",
    )

    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("features", schema="master")}
    if "user_id" not in columns:
        op.add_column(
            "features",
            sa.Column("user_id", sa.BigInteger(), nullable=True),
            schema="master",
        )

    op.execute(
        "IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_master_features_user_id' "
        "AND object_id = OBJECT_ID('master.features')) "
        "CREATE INDEX ix_master_features_user_id ON master.features (user_id)"
    )

    # Existing installations may have a unique constraint/index on feature_name.
    # Per-user permissions require the same feature name for multiple users.
    op.execute(
        "DECLARE @sql NVARCHAR(MAX) = N''; "
        "SELECT @sql = @sql + N'ALTER TABLE master.features DROP CONSTRAINT [' + kc.name + N'];' "
        "FROM sys.key_constraints kc "
        "JOIN sys.index_columns ic ON kc.parent_object_id = ic.object_id "
        "AND kc.unique_index_id = ic.index_id "
        "JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id "
        "WHERE kc.parent_object_id = OBJECT_ID('master.features') "
        "AND kc.type = 'UQ' AND c.name = 'feature_name'; "
        "IF @sql <> N'' EXEC sp_executesql @sql"
    )


def downgrade() -> None:
    op.drop_index("ix_master_features_user_id", table_name="features", schema="master")
    op.drop_column("features", "user_id", schema="master")
