from fastapi.testclient import TestClient

from app.main import app

c = TestClient(app)


def _register(email="owner@acme.com"):
    r = c.post("/api/v1/auth/register",
               json={"email": email, "password": "secret123", "business_name": "Acme"})
    assert r.status_code == 201, r.text
    return r.json()


def test_register_login_and_protected_access():
    data = _register("a1@acme.com")
    headers = {"Authorization": f"Bearer {data['token']}"}
    # no token -> 401
    assert c.post("/api/v1/chat/sessions", json={"user_id": "v"}).status_code == 401
    # with token -> works, workspace comes from JWT
    r = c.post("/api/v1/chat/sessions", json={"user_id": "v"}, headers=headers)
    assert r.status_code == 201
    # login returns a working token
    r = c.post("/api/v1/auth/login", json={"email": "a1@acme.com", "password": "secret123"})
    assert r.status_code == 200
    # wrong password -> 401
    r = c.post("/api/v1/auth/login", json={"email": "a1@acme.com", "password": "wrong!!!!"})
    assert r.status_code == 401


def test_widget_token_can_chat_but_not_manage():
    data = _register("a2@acme.com")
    user_h = {"Authorization": f"Bearer {data['token']}"}
    wt = c.post("/api/v1/widgets/token", headers=user_h).json()["token"]
    widget_h = {"Authorization": f"Bearer {wt}"}
    # widget token can chat
    r = c.post("/api/v1/chat/sessions", json={"user_id": "vis"}, headers=widget_h)
    assert r.status_code == 201
    # widget token CANNOT mint more tokens (user-only endpoint)
    assert c.post("/api/v1/widgets/token", headers=widget_h).status_code == 401


def test_tenant_isolation_via_tokens():
    a = _register("a3@acme.com"); b = _register("b3@other.com")
    ha = {"Authorization": f"Bearer {a['token']}"}
    hb = {"Authorization": f"Bearer {b['token']}"}
    sid = c.post("/api/v1/chat/sessions", json={"user_id": "v"}, headers=ha).json()["id"]
    # workspace B cannot touch A's session — 404, not 403 (don't leak existence)
    r = c.post(f"/api/v1/chat/sessions/{sid}/messages", json={"content": "hi"}, headers=hb)
    assert r.status_code == 404


def test_rate_limit_kicks_in():
    data = _register("a4@acme.com")
    h = {"Authorization": f"Bearer {data['token']}"}
    sid = c.post("/api/v1/chat/sessions", json={"user_id": "v"}, headers=h).json()["id"]
    codes = [c.post(f"/api/v1/chat/sessions/{sid}/messages",
                    json={"content": f"m{i}"}, headers=h).status_code for i in range(25)]
    assert codes.count(200) == 20 and 429 in codes     # limit=20/min, then 429
