"""Instant Telegram alerts for strong new matches, and their buttons (NOT-5)."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app import connections, telegram_bot
from app.matching import instant
from app.models import Application, Match, User
from app.routers import telegram as telegram_router
from tests.conftest import register
from tests.test_matching import _channels, make_job, make_user

API = "https://api.example.run.app"
NOON = datetime(2026, 12, 24, 6, 30, tzinfo=UTC)  # 12:00 in India


class FakeBot:
    def __init__(self, webhook=""):
        self.webhook = webhook
        self.calls: list[tuple[str, dict]] = []
        self.refuse: set[str] = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[1]
        body = json.loads(request.content or b"{}")
        self.calls.append((method, body))
        if method in self.refuse:
            return httpx.Response(400, json={"ok": False, "description": "no"})
        if method == "getWebhookInfo":
            return httpx.Response(200, json={"ok": True, "result": {"url": self.webhook}})
        if method == "getUpdates" and self.webhook:
            return httpx.Response(409, json={"ok": False, "description": "webhook is active"})
        return httpx.Response(200, json={"ok": True, "result": True})

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))

    def sent(self, method="sendMessage") -> list[dict]:
        return [b for m, b in self.calls if m == method]


@pytest.fixture
def db(db_session_factory):
    with db_session_factory() as session:
        yield session


def strong(db, user, n=1, score=90, **kw) -> list[Match]:
    out = []
    for i in range(n):
        _, match = make_job(db, user, company=f"Acme {i}", **kw)
        match.checked = True
        match.score, match.created_at = score - i, NOON - timedelta(hours=1)
        match.reasons = [{"good": True, "text": "Title matches Backend Engineer", "kind": "title"}]
        out.append(match)
    db.commit()
    return out


def run(db, settings, bot, now=NOON, api_url=API):
    with bot.client() as c:
        return instant.run_all(db, settings, api_url, client=c, now=now)


def test_strong_new_matches_are_sent_once_with_buttons(db, settings):
    user = make_user(db)
    _channels(db, user, settings)
    (match,) = strong(db, user)
    strong(db, user, score=79)  # under the alert score
    bot = FakeBot()
    assert run(db, settings, bot) == {user.id: 1}
    (hook,) = bot.sent("setWebhook")
    assert hook["url"] == f"{API}/api/telegram/{user.id}"
    assert hook["allowed_updates"] == ["callback_query"]
    (msg,) = bot.sent()
    assert "<b>90</b>" in msg["text"] and "Acme 0" in msg["text"] and "✅ Title" in msg["text"]
    rows = msg["reply_markup"]["inline_keyboard"]
    assert [b["callback_data"] for b in rows[0]] == [f"s:{match.id}", f"d:{match.id}"]
    assert rows[1][0]["url"] == "https://x/1" and "disable_notification" not in msg
    assert run(db, settings, bot) == {} and len(bot.sent()) == 1


def test_limits_quiet_hours_and_retry(db, settings):
    user = make_user(db)
    _channels(db, user, settings)
    strong(db, user, n=12)
    bot = FakeBot()
    bot.refuse = {"sendMessage"}
    assert run(db, settings, bot) == {}  # nothing marked: tried again next time
    bot.refuse = set()
    counts = [run(db, settings, bot, NOON + timedelta(hours=h)).get(user.id, 0) for h in range(5)]
    assert counts == [3, 3, 3, 1, 0]
    late = NOON + timedelta(hours=25, minutes=1) - timedelta(hours=14)
    bot.calls.clear()
    strong(db, user, location="Bangalore")
    for m in db.scalars(select(Match)):
        m.alerted_at = None if m.alerted_at is None else NOON - timedelta(days=3)
        m.created_at = late
    db.commit()
    assert run(db, settings, bot, late)
    assert all(m["disable_notification"] for m in bot.sent())


def test_not_sent_when_off_old_acted_on_or_in_the_digest(db, settings):
    user = make_user(db)
    _channels(db, user, settings)
    old, saved, digested, out, applied = strong(db, user, n=5)
    old.created_at = NOON - timedelta(days=5)
    saved.status, digested.digested_at, out.filtered = "saved", NOON, True
    db.add(Application(user_id=user.id, job_id=applied.job_id, state="applied"))
    db.commit()
    bot = FakeBot()
    assert run(db, settings, bot) == {} and bot.calls == []
    other = make_user(db, email="off@example.com", notify_matches=False)
    _channels(db, other, settings)
    strong(db, other)
    assert run(db, settings, bot) == {} and bot.calls == []


@pytest.mark.parametrize("webhook, api_url", [("https://other.app/hook", API), ("", None)])
def test_without_a_webhook_the_alert_only_links_the_job(db, settings, webhook, api_url):
    user = make_user(db)
    _channels(db, user, settings)
    strong(db, user)
    bot = FakeBot(webhook)
    assert run(db, settings, bot, api_url=api_url) == {user.id: 1}
    assert bot.sent("setWebhook") == []
    rows = bot.sent()[0]["reply_markup"]["inline_keyboard"]
    assert rows == [[{"text": "Open the job", "url": "https://x/1"}]]


def test_button_presses(client, db_session_factory, settings, monkeypatch):
    bot = FakeBot()
    monkeypatch.setattr(telegram_router, "bot_client", bot.client)
    me = register(client)
    with db_session_factory() as db:
        user = db.get(User, me["id"])
        _channels(db, user, settings)
        (mine,) = strong(db, user)
        other = make_user(db, email="other@example.com")
        (theirs,) = strong(db, other)
        mine_id, theirs_id = mine.id, theirs.id
    secret = telegram_bot.webhook_secret(me["id"], "123:abc", settings)

    def press(data, token=secret, chat=42):
        update = {
            "callback_query": {
                "id": "q1",
                "data": data,
                "message": {"message_id": 7, "chat": {"id": chat}},
            }
        }
        headers = {"X-Telegram-Bot-Api-Secret-Token": token}
        return client.post(f"/api/telegram/{me['id']}", json=update, headers=headers)

    def status(match_id):
        with db_session_factory() as db:
            return db.get(Match, match_id).status

    assert press(f"s:{mine_id}", token="wrong").status_code == 403
    assert client.post("/api/telegram/999", json={}).status_code == 403
    assert press(f"s:{mine_id}", chat=43).status_code == 200  # someone else's chat
    assert status(mine_id) == "new" and bot.calls == []

    assert press(f"s:{mine_id}").status_code == 200
    assert status(mine_id) == "saved"
    assert bot.sent("answerCallbackQuery")[0]["text"] == "Saved to your tracker"
    edited = bot.sent("editMessageReplyMarkup")[0]["reply_markup"]["inline_keyboard"]
    assert edited[0][0]["callback_data"] == f"u:{mine_id}"
    press(f"u:{mine_id}")
    assert status(mine_id) == "shown"
    press(f"d:{mine_id}")
    assert status(mine_id) == "dismissed"

    press(f"s:{theirs_id}")  # another user's job
    assert status(theirs_id) == "new"
    for junk in ("", "x:1", "s:abc"):
        assert press(junk).status_code == 200


def test_find_chat_id_steps_around_our_own_webhook():
    ours = FakeBot(f"{API}/api/telegram/1")
    chat, r = connections.find_telegram_chat_id("t", 1, ours.client())
    assert chat is None and "/start" in r.message and ours.sent("deleteWebhook")
    theirs = FakeBot("https://other.app/hook")
    _, r = connections.find_telegram_chat_id("t", 1, theirs.client())
    assert "has a webhook" in r.message and not theirs.sent("deleteWebhook")


def test_the_scheduler_call_tells_the_run_its_public_address(client, settings, monkeypatch):
    from app import jobs

    settings.cron_secret = "s3cret"
    monkeypatch.setitem(jobs.JOBS, "tick", lambda api_url: {"url": api_url})
    headers = {"X-EE-Cron-Secret": "s3cret"}
    assert client.post("/api/jobs/tick", headers=headers).json()["url"] is None
    r = client.post("/api/jobs/tick", headers={**headers, "Host": "api.example.run.app"})
    assert r.json()["url"] == API
