/*
    SQL Server migration for refresh-token persistence.

    Relationship:
        chat.users.id (one user)  1 ────<  many chat.refresh_tokens.user_id

    Run this against the database containing chat.users. It is idempotent:
    safely runnable more than once.
*/

SET XACT_ABORT ON;
GO

IF OBJECT_ID(N'chat.users', N'U') IS NULL
    THROW 50001, 'Required table chat.users does not exist. Create the users table first.', 1;
GO

IF OBJECT_ID(N'chat.refresh_tokens', N'U') IS NULL
BEGIN
    CREATE TABLE chat.refresh_tokens (
        /* JWT jti; it uniquely identifies one refresh-token session. */
        id           VARCHAR(64)       NOT NULL,
        /* Foreign key to the primary key used by chat.users. */
        user_id      BIGINT            NOT NULL,
        /* SHA-256 hash only; never store the raw refresh token. */
        token_hash   CHAR(64)           NOT NULL,
        expires_at   DATETIMEOFFSET(7) NOT NULL,
        is_revoked   BIT               NOT NULL
            CONSTRAINT DF_refresh_tokens_revoked DEFAULT (0),
        created_at   DATETIMEOFFSET(7) NOT NULL
            CONSTRAINT DF_refresh_tokens_created DEFAULT (SYSUTCDATETIME()),
        revoked_at   DATETIMEOFFSET(7) NULL,

        CONSTRAINT PK_refresh_tokens PRIMARY KEY (id),
        CONSTRAINT FK_refresh_tokens_user
            FOREIGN KEY (user_id) REFERENCES chat.users(id)
    );
END;
GO

/* Add the link as well when upgrading an existing partial table. */
IF NOT EXISTS (
    SELECT 1
    FROM sys.foreign_keys
    WHERE name = N'FK_refresh_tokens_user'
      AND parent_object_id = OBJECT_ID(N'chat.refresh_tokens')
)
BEGIN
    ALTER TABLE chat.refresh_tokens WITH CHECK
        ADD CONSTRAINT FK_refresh_tokens_user
            FOREIGN KEY (user_id) REFERENCES chat.users(id);
END;
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID(N'chat.refresh_tokens')
      AND name = N'IX_refresh_tokens_user_id'
)
    CREATE INDEX IX_refresh_tokens_user_id ON chat.refresh_tokens(user_id);
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID(N'chat.refresh_tokens')
      AND name = N'IX_refresh_tokens_expires_at'
)
    CREATE INDEX IX_refresh_tokens_expires_at ON chat.refresh_tokens(expires_at);
GO

/* Optional verification query. */
SELECT
    rt.id AS refresh_token_id,
    rt.user_id,
    u.email AS user_email,
    rt.expires_at,
    rt.is_revoked,
    rt.created_at,
    rt.revoked_at
FROM chat.refresh_tokens AS rt
INNER JOIN chat.users AS u ON u.id = rt.user_id;
GO
