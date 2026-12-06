from app.core.permissions import Role
from tests.conftest import PASSWORD


def test_login_success_and_me(client, data, auth):
    user = data["users"][("a", Role.REVIEWER)]
    r = client.get("/api/auth/me", headers=auth(user))
    assert r.status_code == 200
    body = r.json()
    assert body["role"] == "reviewer"
    assert body["org_name"] == "Acme Retail"
    assert "review:write" in body["permissions"]
    assert "config:promote" not in body["permissions"]


def test_wrong_password_and_unknown_email_look_identical(client, data):
    user = data["users"][("a", Role.REVIEWER)]
    r1 = client.post("/api/auth/login", json={"email": user.email, "password": "wrong-password"})
    r2 = client.post("/api/auth/login", json={"email": "nobody@nowhere.com", "password": PASSWORD})
    assert r1.status_code == r2.status_code == 401
    assert r1.json() == r2.json()


def test_missing_or_garbage_token_is_401(client, data):
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401


def test_deactivation_takes_effect_on_existing_token(client, data, auth, db_session):
    user = data["users"][("a", Role.SUPPORT_AGENT)]
    headers = auth(user)
    user.is_active = False
    db_session.commit()
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_inactive_org_blocks_login(client, data, db_session):
    data["orgs"]["b"].is_active = False
    db_session.commit()
    user = data["users"][("b", Role.ORG_ADMIN)]
    r = client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
    assert r.status_code == 403
