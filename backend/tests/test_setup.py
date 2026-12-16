from app.models import Credential
from app.schemas import CheckResult
from app.setup_steps import STEPS


def test_checklist_lists_all_steps_and_ticks(authed):
    steps = authed.get("/api/setup/steps").json()
    assert [s["key"] for s in steps] == [s.key for s in STEPS]
    assert not any(s["done"] for s in steps)
    r = authed.patch("/api/setup/steps/naukri_profile", json={"done": True})
    assert r.json()["done"] is True
    steps = {s["key"]: s for s in authed.get("/api/setup/steps").json()}
    assert steps["naukri_profile"]["done"] is True
    assert authed.patch("/api/setup/steps/nope", json={"done": True}).status_code == 404


def test_checklist_covers_spec_sources():
    keys = {s.key for s in STEPS}
    for needed in (
        "gmail_2sv",
        "gmail_app_password",
        "naukri_profile",
        "linkedin_alerts",
        "wellfound_alerts",
        "instahyre_alerts",
        "cutshort_alerts",
        "waas_alerts",
    ):
        assert needed in keys


def test_connection_defaults(authed):
    conns = {c["kind"]: c for c in authed.get("/api/setup/connections").json()}
    assert set(conns) == {"imap", "smtp", "telegram", "llm", "adzuna", "jooble"}
    assert conns["imap"]["settings"]["host"] == "imap.gmail.com"
    assert conns["llm"]["settings"]["base_url"].startswith("https://")
    assert conns["imap"]["has_secret"] is False


def test_secret_is_encrypted_at_rest_and_never_returned(authed, db_session_factory):
    r = authed.put(
        "/api/setup/connections/imap",
        json={"settings": {"username": "me.jobs@gmail.com"}, "secret": "abcd efgh ijkl mnop"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["has_secret"] is True
    assert "abcd" not in r.text
    with db_session_factory() as db:
        cred = db.query(Credential).one()
        assert cred.secret_encrypted and "abcd" not in cred.secret_encrypted
    # keep secret when omitted, clear on empty string
    authed.put("/api/setup/connections/imap", json={"settings": {"port": 993}})
    assert authed.get("/api/setup/connections").json()[0]["has_secret"] is True
    authed.put("/api/setup/connections/imap", json={"secret": ""})
    assert authed.get("/api/setup/connections").json()[0]["has_secret"] is False


def test_unknown_fields_rejected(authed):
    r = authed.put("/api/setup/connections/imap", json={"settings": {"evil": "x"}})
    assert r.status_code == 422
    r = authed.put("/api/setup/connections/llm", json={"settings": {"url": "x"}})
    assert r.status_code == 422


def test_missing_encryption_key_gives_clear_error(authed, settings):
    settings.encryption_key = ""
    r = authed.put("/api/setup/connections/telegram", json={"secret": "123:abc"})
    assert r.status_code == 503
    assert "EE_ENCRYPTION_KEY" in r.json()["detail"]


def test_passing_test_ticks_auto_step(authed, monkeypatch):
    seen = {}

    def fake_imap(conf, secret, timeout):
        seen["secret"] = secret
        return CheckResult(ok=True, message="Connected")

    monkeypatch.setattr("app.connections.test_imap", fake_imap)
    authed.put(
        "/api/setup/connections/imap",
        json={"settings": {"username": "me@gmail.com"}, "secret": "abcd efgh ijkl mnop"},
    )
    r = authed.post("/api/setup/connections/imap/test")
    assert r.json()["ok"] is True
    assert seen["secret"] == "abcdefghijklmnop"  # spaces from Google's display removed
    steps = {s["key"]: s for s in authed.get("/api/setup/steps").json()}
    assert steps["imap_test"]["done"] is True
    conn = authed.get("/api/setup/connections").json()[0]
    assert conn["last_test_ok"] is True


def test_failed_test_does_not_tick(authed, monkeypatch):
    monkeypatch.setattr(
        "app.connections.test_llm",
        lambda conf, key, timeout: CheckResult(ok=False, message="Can't reach the API"),
    )
    r = authed.post("/api/setup/connections/llm/test")
    assert r.json() == {"ok": False, "message": "Can't reach the API", "detail": None}
    steps = {s["key"]: s for s in authed.get("/api/setup/steps").json()}
    assert steps["llm_test"]["done"] is False


def test_llm_falls_back_to_instance_key(authed, settings, monkeypatch):
    seen = {}

    def fake(conf, key, timeout):
        seen["key"] = key
        return CheckResult(ok=True, message="ok")

    monkeypatch.setattr("app.connections.test_llm", fake)
    settings.llm_api_key = "shared"
    authed.post("/api/setup/connections/llm/test")
    assert seen["key"] == "shared"
    authed.put("/api/setup/connections/llm", json={"secret": "mine"})
    authed.post("/api/setup/connections/llm/test")
    assert seen["key"] == "mine"


def test_connections_isolated_per_user(client):
    from tests.conftest import register

    register(client, "a@example.com")
    client.put("/api/setup/connections/smtp", json={"settings": {"username": "a@gmail.com"}})
    client.post("/api/auth/logout")
    register(client, "b@example.com")
    smtp = [c for c in client.get("/api/setup/connections").json() if c["kind"] == "smtp"][0]
    assert smtp["settings"]["username"] == ""
