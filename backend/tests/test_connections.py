"""Unit tests for the testers, with network calls mocked."""

import imaplib
import smtplib
import socket

import httpx

from app import connections


def mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


# --- Hosted LLM ---

GROQ = "https://api.groq.com/openai/v1"


def test_llm_ok_sends_bearer_key():
    seen = {}

    def handler(req):
        seen["auth"] = req.headers.get("authorization")
        seen["url"] = str(req.url)
        return httpx.Response(200, json={"data": [{"id": "openai/gpt-oss-20b"}]})

    r = connections.test_llm(
        {"base_url": GROQ + "/", "model": "openai/gpt-oss-20b"}, "k", 1, mock_client(handler)
    )
    assert r.ok
    assert seen == {"auth": "Bearer k", "url": GROQ + "/models"}


def test_llm_accepts_gemini_model_prefix():
    client = mock_client(
        lambda req: httpx.Response(200, json={"data": [{"id": "models/gemini-2.5-flash"}]})
    )
    r = connections.test_llm(
        {"base_url": "https://g/v1", "model": "gemini-2.5-flash"}, "k", 1, client
    )
    assert r.ok


def test_llm_model_missing_lists_models():
    client = mock_client(lambda req: httpx.Response(200, json={"data": [{"id": "x"}]}))
    r = connections.test_llm({"base_url": GROQ, "model": "y"}, "k", 1, client)
    assert not r.ok and "isn't offered" in r.message and "x" in r.detail


def test_llm_bad_key():
    client = mock_client(lambda req: httpx.Response(401, json={"error": "invalid"}))
    r = connections.test_llm({"base_url": GROQ, "model": "m"}, "bad", 1, client)
    assert not r.ok and "rejected the API key" in r.message


def test_llm_unreachable():
    def boom(req):
        raise httpx.ConnectError("refused")

    r = connections.test_llm(
        {"base_url": "https://nope/v1", "model": "m"}, "k", 1, mock_client(boom)
    )
    assert not r.ok and "Check the API URL" in r.message


def test_llm_requires_key():
    r = connections.test_llm({"base_url": GROQ, "model": "m"}, None, 1)
    assert not r.ok and "API key" in r.message


# --- Telegram ---


def test_telegram_bad_token():
    r = connections.test_telegram(
        {},
        "bad",
        1,
        mock_client(lambda req: httpx.Response(401, json={"description": "Unauthorized"})),
    )
    assert not r.ok and "BotFather" in r.message


def test_telegram_needs_chat_id():
    client = mock_client(lambda req: httpx.Response(200, json={"result": {"username": "eebot"}}))
    r = connections.test_telegram({"chat_id": ""}, "t", 1, client)
    assert not r.ok and "@eebot" in r.message and "/start" in r.message


def test_telegram_sends_message():
    def handler(req):
        if req.url.path.endswith("/getMe"):
            return httpx.Response(200, json={"result": {"username": "eebot"}})
        assert req.url.path.endswith("/sendMessage")
        return httpx.Response(200, json={"ok": True})

    r = connections.test_telegram({"chat_id": "42"}, "t", 1, mock_client(handler))
    assert r.ok


def test_telegram_blocked():
    def handler(req):
        if req.url.path.endswith("/getMe"):
            return httpx.Response(200, json={"result": {"username": "eebot"}})
        return httpx.Response(403, json={"description": "Forbidden: bot was blocked by the user"})

    r = connections.test_telegram({"chat_id": "42"}, "t", 1, mock_client(handler))
    assert not r.ok and "Start" in r.message


def test_find_chat_id_picks_latest_private_chat():
    updates = {
        "result": [
            {"message": {"chat": {"id": 1, "type": "private", "first_name": "Old"}}},
            {"message": {"chat": {"id": -5, "type": "group"}}},
            {"message": {"chat": {"id": 7, "type": "private", "username": "deva"}}},
        ]
    }
    chat_id, r = connections.find_telegram_chat_id(
        "t", 1, mock_client(lambda req: httpx.Response(200, json=updates))
    )
    assert chat_id == "7" and r.ok


def test_find_chat_id_none_yet():
    chat_id, r = connections.find_telegram_chat_id(
        "t", 1, mock_client(lambda req: httpx.Response(200, json={"result": []}))
    )
    assert chat_id is None and "/start" in r.message


# --- IMAP / SMTP ---


class FakeIMAP:
    def __init__(self, host, port, timeout=None):
        self.host = host

    def login(self, user, pw):
        if pw != "good":
            raise imaplib.IMAP4.error("b'[AUTHENTICATIONFAILED] Invalid credentials (Failure)'")

    def select(self, mailbox, readonly=False):
        assert readonly is True
        return "OK", [b"12"]

    def logout(self):
        pass


IMAP_CONF = {"host": "imap.gmail.com", "port": 993, "username": "me@gmail.com"}


def test_imap_ok(monkeypatch):
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    r = connections.test_imap(IMAP_CONF, "good", 1)
    assert r.ok and "12 messages" in r.message


def test_imap_bad_password(monkeypatch):
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    r = connections.test_imap(IMAP_CONF, "bad", 1)
    assert not r.ok and "app password" in r.message


def test_imap_unknown_host(monkeypatch):
    def raise_dns(*a, **k):
        raise socket.gaierror("Name or service not known")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", raise_dns)
    r = connections.test_imap(IMAP_CONF, "good", 1)
    assert not r.ok and "Can't find the server" in r.message


def test_imap_missing_password():
    r = connections.test_imap(IMAP_CONF, None, 1)
    assert not r.ok and "app password" in r.message


class FakeSMTP:
    sent = []

    def __init__(self, host, port, timeout=None):
        pass

    def login(self, user, pw):
        if pw != "good":
            raise smtplib.SMTPAuthenticationError(535, b"Username and Password not accepted")

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)

    def quit(self):
        pass


SMTP_CONF = {"host": "smtp.gmail.com", "port": 465, "username": "me@gmail.com"}


def test_smtp_login_only(monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    FakeSMTP.sent.clear()
    r = connections.test_smtp(SMTP_CONF, "good", 1)
    assert r.ok and not FakeSMTP.sent


def test_smtp_send_test_email(monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    FakeSMTP.sent.clear()
    r = connections.test_smtp(SMTP_CONF, "good", 1, send_to="me@gmail.com")
    assert r.ok and FakeSMTP.sent[0]["To"] == "me@gmail.com"


def test_smtp_bad_password(monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    r = connections.test_smtp(SMTP_CONF, "bad", 1)
    assert not r.ok and "app password" in r.message
