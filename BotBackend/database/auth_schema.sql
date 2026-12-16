/* SQL Server migration for the authentication flow. Run once before deployment. */
IF COL_LENGTH('chat.users', 'role') IS NULL
    ALTER TABLE chat.users ADD role VARCHAR(32) NOT NULL
        CONSTRAINT DF_chat_users_role DEFAULT ('user');
GO

IF OBJECT_ID('chat.refresh_tokens', 'U') IS NULL
BEGIN
    CREATE TABLE chat.refresh_tokens (
        id VARCHAR(64) NOT NULL PRIMARY KEY,
        user_id BIGINT NOT NULL,
        token_hash CHAR(64) NOT NULL,
        expires_at DATETIMEOFFSET(7) NOT NULL,
        is_revoked BIT NOT NULL CONSTRAINT DF_refresh_tokens_revoked DEFAULT (0),
        created_at DATETIMEOFFSET(7) NOT NULL CONSTRAINT DF_refresh_tokens_created DEFAULT (SYSUTCDATETIME()),
        revoked_at DATETIMEOFFSET(7) NULL,
        CONSTRAINT FK_refresh_tokens_user FOREIGN KEY (user_id) REFERENCES chat.users(id)
    );
    CREATE INDEX IX_refresh_tokens_user_id ON chat.refresh_tokens(user_id);
    CREATE INDEX IX_refresh_tokens_expires_at ON chat.refresh_tokens(expires_at);
END
GO

/* Existing users must have a role before issuing access tokens. */
UPDATE chat.users SET role = 'user' WHERE role IS NULL;
GO
