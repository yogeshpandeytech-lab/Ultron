"""/auth/UpdatePassword must not change a password from an email address alone: a correct OTP comes first."""
import pytest

from app.core.exceptions import AuthError
from app.services.routes import auth_service as module


class FakeRedis:
    def __init__(self):
        self.data = {}

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def get(self, key):
        return self.data.get(key)

    async def delete(self, key):
        return 1 if self.data.pop(key, None) is not None else 0


class FakeUsers:
    def __init__(self):
        self.changed = 0

    async def get_by_email(self, email):
        return type("U", (), {"id": 1})()

    async def update_password_hash(self, user, hashed):
        self.changed += 1

    async def revoke_all_refresh_tokens_for_user(self, user_id):
        pass

    async def commit(self):
        pass


@pytest.fixture
def service(monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr(module, "get_redis", lambda: redis)
    users = FakeUsers()
    svc = module.AuthService(users)
    return svc, users


@pytest.mark.asyncio
async def test_no_otp_no_password_change(service):
    svc, users = service
    with pytest.raises(AuthError):
        await svc.update_password_direct(email="owner@example.com", new_password="Str0ng!Passw0rd#")
    assert users.changed == 0


@pytest.mark.asyncio
async def test_correct_otp_allows_one_change(service, monkeypatch):
    svc, users = service
    monkeypatch.setattr(module, "validate_password_strength", lambda pwd: None)
    otp = await svc.create_email_otp(email="owner@example.com")
    assert await svc.verify_email_otp(email="owner@example.com", otp="000000") is False
    assert await svc.verify_email_otp(email="owner@example.com", otp=otp) is True
    await svc.update_password_direct(email="Owner@Example.com", new_password="Str0ng!Passw0rd#")
    assert users.changed == 1
    with pytest.raises(AuthError):  # the clearance is used up
        await svc.update_password_direct(email="owner@example.com", new_password="Str0ng!Passw0rd#")

