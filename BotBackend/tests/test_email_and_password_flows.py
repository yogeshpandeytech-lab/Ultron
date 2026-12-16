import pytest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient

from app.main import app
from app.config import settings
from app.core.security import hash_password, verify_password
from app.providers.email.factory import make_email_provider
from app.providers.email.dummy import DummyEmailProvider
from app.providers.email.base import EmailMessage


@pytest.fixture
def client():
    return TestClient(app)


def test_email_factory_fallback_when_unconfigured():
    with patch.object(settings, "SMTP_USER", ""), patch.object(settings, "SMTP_PASSWORD", ""), patch.object(settings, "DEBUG", True):
        provider = make_email_provider()
        assert isinstance(provider, DummyEmailProvider)


@pytest.mark.asyncio
async def test_dummy_email_provider_logging():
    provider = DummyEmailProvider()
    msg = EmailMessage(
        to="test@example.com",
        subject="Password Reset",
        html_body="<p>Click here: https://example.com/reset?token=xyz123</p>",
        text_body="Click here: https://example.com/reset?token=xyz123",
    )
    # Should execute cleanly without error
    await provider.send(msg)


@pytest.mark.asyncio
async def test_auth_service_password_reset_fallback(monkeypatch):
    from app.services.routes.auth_service import AuthService
    from app.db.tables import User

    # Mock user repository
    mock_user = User(
        id=99,
        email="operator@nexus.local",
        Password=hash_password("OldStrong!Pass1"),
        is_guest=False,
        is_deleted=False,
        role=4,
    )

    mock_repo = AsyncMock()
    mock_repo.get_by_email.return_value = mock_user
    mock_repo.get_by_id.return_value = mock_user
    mock_repo.update_password_hash = AsyncMock()
    mock_repo.revoke_all_refresh_tokens_for_user = AsyncMock()
    mock_repo.commit = AsyncMock()

    # Force redis to simulate connection failure (raise ConnectionError)
    with patch("app.services.routes.auth_service.get_redis") as mock_get_redis:
        mock_redis = AsyncMock()
        mock_redis.set.side_effect = ConnectionError("Redis is offline")
        mock_redis.get.side_effect = ConnectionError("Redis is offline")
        mock_get_redis.return_value = mock_redis

        svc = AuthService(mock_repo)

        # 1. Create reset token with Redis down -> should fall back to memory store
        token = await svc.create_password_reset_token(email="operator@nexus.local")
        assert token is not None
        assert len(token) > 20

        # 2. Reset password with Redis down -> should find token in fallback store
        await svc.reset_password(token=token, password="Dummy_Sample_Pass123!")

        # Verify update_password_hash was called and revoked tokens
        assert mock_repo.update_password_hash.called
        assert mock_repo.revoke_all_refresh_tokens_for_user.called
        assert mock_repo.commit.called


@pytest.mark.asyncio
async def test_auth_service_change_password_by_old_password():
    from app.services.routes.auth_service import AuthService
    from app.db.tables import User
    from app.core.exceptions import AuthError

    current_hash = hash_password("Dummy_Curr_Pass123!")
    mock_user = User(
        id=101,
        email="owner@nexus.local",
        Password=current_hash,
        is_guest=False,
        is_deleted=False,
        role=4,
    )

    mock_repo = AsyncMock()
    mock_repo.get_by_email.return_value = mock_user
    mock_repo.update_password_hash = AsyncMock()
    mock_repo.revoke_all_refresh_tokens_for_user = AsyncMock()
    mock_repo.commit = AsyncMock()

    svc = AuthService(mock_repo)

    # 1. Incorrect current password rejected
    with pytest.raises(AuthError, match="Current password is incorrect"):
        await svc.change_password_by_old_password(
            email="owner@nexus.local",
            old_password="Dummy_Wrong_Pass123!",
            new_password="Dummy_New_Pass123!",
        )

    # 2. Same password rejected
    with pytest.raises(AuthError, match="New password cannot be the same"):
        await svc.change_password_by_old_password(
            email="owner@nexus.local",
            old_password="Dummy_Curr_Pass123!",
            new_password="Dummy_Curr_Pass123!",
        )

    # 3. Successful change
    await svc.change_password_by_old_password(
        email="owner@nexus.local",
        old_password="Dummy_Curr_Pass123!",
        new_password="Dummy_Super_Pass123!",
    )
    assert mock_repo.update_password_hash.called
    assert mock_repo.commit.called


def test_api_change_password_endpoint(client):
    # Verify the endpoint routes exist and handle validation
    res = client.post("/api/v1/auth/change-password", json={
        "oldpassword": "somepassword",
        "newpassword": "weak",
    })
    # Should reject weak password with 422
    assert res.status_code == 422

    # Verify alias ChangePasswordByOldPassword also exists
    res_alias = client.post("/api/v1/auth/ChangePasswordByOldPassword", json={
        "oldpassword": "somepassword",
        "newpassword": "weak",
    })
    assert res_alias.status_code == 422
