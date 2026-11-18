from tests.conftest import register


def test_register_sets_session_and_me_works(client):
    user = register(client)
    assert user["email"] == "deva@example.com"
    assert client.get("/api/auth/me").json()["id"] == user["id"]


def test_email_is_case_insensitive_and_unique(client):
    register(client, email="Deva@Example.com")
    r = client.post(
        "/api/auth/register", json={"email": "deva@example.com", "password": "another-pass"}
    )
    assert r.status_code == 409


def test_login_logout(client):
    register(client)
    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401
    bad = client.post(
        "/api/auth/login", json={"email": "deva@example.com", "password": "nope-nope"}
    )
    assert bad.status_code == 401
    ok = client.post(
        "/api/auth/login", json={"email": "DEVA@example.com", "password": "correct-horse"}
    )
    assert ok.status_code == 200
    assert client.get("/api/auth/me").status_code == 200


def test_short_password_rejected(client):
    r = client.post("/api/auth/register", json={"email": "a@b.co", "password": "short"})
    assert r.status_code == 422


def test_user_cap(client, settings):
    settings.max_users = 2
    register(client, "a@example.com")
    register(client, "b@example.com")
    r = client.post("/api/auth/register", json={"email": "c@example.com", "password": "12345678"})
    assert r.status_code == 403
    info = client.get("/api/auth/instance").json()
    assert info == {"users": 2, "max_users": 2, "signup_open": False}


def test_signup_can_be_disabled(client, settings):
    settings.allow_signup = False
    r = client.post("/api/auth/register", json={"email": "a@b.co", "password": "12345678"})
    assert r.status_code == 403


def test_tampered_cookie_is_rejected(client):
    register(client)
    client.cookies.set("ee_session", client.cookies.get("ee_session") + "x")
    assert client.get("/api/auth/me").status_code == 401


def test_update_timezone(authed):
    assert authed.patch("/api/auth/me", json={"timezone": "Mars/Base"}).status_code == 422
    r = authed.patch("/api/auth/me", json={"timezone": "Europe/Berlin", "display_name": " Deva "})
    assert r.json()["timezone"] == "Europe/Berlin"
    assert r.json()["display_name"] == "Deva"


def test_protected_routes_need_login(client):
    for path in ("/api/preferences", "/api/setup/steps", "/api/setup/connections"):
        assert client.get(path).status_code == 401
