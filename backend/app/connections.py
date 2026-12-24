"""Connection tests for IMAP, SMTP, Telegram, the hosted LLM and job-search APIs (SET-3).

Each tester takes the non-secret settings plus the decrypted secret and returns a
CheckResult whose message says, in plain words, what to fix.
"""

import imaplib
import smtplib
import socket
import ssl
from email.message import EmailMessage

import httpx

from app.schemas import CheckResult

DEFAULTS: dict[str, dict] = {
    "imap": {"host": "imap.gmail.com", "port": 993, "username": ""},
    "smtp": {"host": "smtp.gmail.com", "port": 465, "username": "", "from_name": "EmployExpress"},
    "telegram": {"chat_id": ""},
    "llm": {"base_url": "", "model": ""},  # filled from instance settings when empty
    # Job-search APIs for proactive discovery (DISC-8). Both optional.
    "adzuna": {"app_id": ""},
    "jooble": {"host": "jooble.org"},
}

ALLOWED_FIELDS: dict[str, set[str]] = {k: set(v) for k, v in DEFAULTS.items()}

SECRET_LABEL = {
    "imap": "app password",
    "smtp": "app password",
    "telegram": "bot token",
    "llm": "API key",
    "adzuna": "app key",
    "jooble": "API key",
}


def _network_error(exc: BaseException, host: str, port: int | str) -> CheckResult | None:
    if isinstance(exc, socket.gaierror):
        return CheckResult(
            ok=False,
            message=f"Can't find the server {host}. Check the host name "
            "and your internet connection.",
            detail=str(exc),
        )
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return CheckResult(
            ok=False,
            message=f"{host}:{port} didn't answer in time. Check the port "
            "and whether a firewall blocks it.",
            detail=str(exc),
        )
    if isinstance(exc, ConnectionRefusedError):
        return CheckResult(
            ok=False,
            message=f"{host} refused the connection on port {port}. Check the port.",
            detail=str(exc),
        )
    if isinstance(exc, ssl.SSLError):
        return CheckResult(
            ok=False,
            message=f"Secure connection to {host}:{port} failed. Check "
            "the port (IMAP 993, SMTP 465 or 587).",
            detail=str(exc),
        )
    if isinstance(exc, OSError):
        return CheckResult(ok=False, message=f"Couldn't connect to {host}:{port}.", detail=str(exc))
    return None


def _missing(fields: dict[str, str]) -> CheckResult | None:
    empty = [label for label, value in fields.items() if not value]
    if empty:
        return CheckResult(ok=False, message="Fill in " + ", ".join(empty) + " first.")
    return None


# --- IMAP --------------------------------------------------------------------


def test_imap(settings: dict, secret: str | None, timeout: float) -> CheckResult:
    host, port, user = settings.get("host"), settings.get("port"), settings.get("username")
    if err := _missing({"host": host, "port": port, "email address": user, "app password": secret}):
        return err
    try:
        conn = imaplib.IMAP4_SSL(host, int(port), timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return _network_error(exc, host, port) or CheckResult(
            ok=False, message="Couldn't connect to the IMAP server.", detail=str(exc)
        )
    try:
        try:
            conn.login(user, secret)
        except imaplib.IMAP4.error as exc:
            text = str(exc)
            if "AUTHENTICATIONFAILED" in text or "Invalid credentials" in text:
                msg = (
                    "The server rejected the email or app password. Use the 16-character app "
                    "password, not your Google password."
                )
            else:
                msg = "Sign-in failed."
            return CheckResult(ok=False, message=msg, detail=text)
        status, data = conn.select("INBOX", readonly=True)
        if status != "OK":
            return CheckResult(
                ok=False, message="Signed in, but couldn't open INBOX.", detail=str(data)
            )
        count = int(data[0]) if data and data[0] else 0
        return CheckResult(
            ok=True, message=f"Connected to {user}. INBOX has {count} messages (opened read-only)."
        )
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass


# --- SMTP --------------------------------------------------------------------


def test_smtp(
    settings: dict, secret: str | None, timeout: float, send_to: str | None = None
) -> CheckResult:
    host, port, user = settings.get("host"), settings.get("port"), settings.get("username")
    if err := _missing({"host": host, "port": port, "email address": user, "app password": secret}):
        return err
    port = int(port)
    try:
        if port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=timeout)
        else:
            server = smtplib.SMTP(host, port, timeout=timeout)
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
    except Exception as exc:  # noqa: BLE001
        return _network_error(exc, host, port) or CheckResult(
            ok=False, message="Couldn't connect to the SMTP server.", detail=str(exc)
        )
    try:
        try:
            server.login(user, secret)
        except smtplib.SMTPAuthenticationError as exc:
            return CheckResult(
                ok=False,
                message="The server rejected the email or app password. "
                "Use the 16-character app password.",
                detail=str(exc),
            )
        except smtplib.SMTPException as exc:
            return CheckResult(ok=False, message="Sign-in failed.", detail=str(exc))
        if not send_to:
            return CheckResult(ok=True, message=f"Signed in to {host} as {user}.")
        msg = EmailMessage()
        msg["From"] = f"{settings.get('from_name') or 'EmployExpress'} <{user}>"
        msg["To"] = send_to
        msg["Subject"] = "EmployExpress test email"
        msg.set_content("Your EmployExpress email digests will arrive like this.")
        try:
            server.send_message(msg)
        except smtplib.SMTPException as exc:
            return CheckResult(
                ok=False, message="Signed in, but sending the test email failed.", detail=str(exc)
            )
        return CheckResult(ok=True, message=f"Signed in and sent a test email to {send_to}.")
    finally:
        try:
            server.quit()
        except Exception:  # noqa: BLE001
            pass


# --- Telegram ------------------------------------------------------------------

TELEGRAM_API = "https://api.telegram.org"
WEBHOOK_PATH = "/api/telegram/"  # followed by the user id (app/telegram_bot.py)


def _telegram_error(resp: httpx.Response) -> str:
    try:
        return resp.json().get("description", resp.text)
    except ValueError:
        return resp.text


def test_telegram(
    settings: dict, secret: str | None, timeout: float, client: httpx.Client | None = None
) -> CheckResult:
    if not secret:
        return CheckResult(ok=False, message="Fill in the bot token first.")
    own = client is None
    client = client or httpx.Client(timeout=timeout)
    try:
        try:
            me = client.get(f"{TELEGRAM_API}/bot{secret}/getMe")
        except httpx.HTTPError as exc:
            return CheckResult(
                ok=False,
                message="Couldn't reach Telegram. Check your internet connection.",
                detail=str(exc),
            )
        if me.status_code in (401, 404):
            return CheckResult(
                ok=False,
                message="Telegram rejected the bot token. Copy it again from @BotFather.",
                detail=_telegram_error(me),
            )
        if me.status_code != 200:
            return CheckResult(
                ok=False, message="Telegram returned an error.", detail=_telegram_error(me)
            )
        bot = me.json().get("result", {}).get("username", "your bot")
        chat_id = settings.get("chat_id")
        if not chat_id:
            return CheckResult(
                ok=False,
                message=f"Token works for @{bot}. Now send /start to the "
                "bot and press Find my chat ID.",
            )
        sent = client.post(
            f"{TELEGRAM_API}/bot{secret}/sendMessage",
            json={"chat_id": chat_id, "text": "EmployExpress test: alerts will arrive here."},
        )
        if sent.status_code == 200:
            return CheckResult(ok=True, message=f"@{bot} sent you a test message.")
        desc = _telegram_error(sent)
        if sent.status_code == 403:
            msg = f"@{bot} can't message you. Open the bot in Telegram and press Start."
        elif "chat not found" in desc.lower():
            msg = "Chat not found. Send /start to the bot, then press Find my chat ID."
        else:
            msg = "Telegram couldn't deliver the test message."
        return CheckResult(ok=False, message=msg, detail=desc)
    finally:
        if own:
            client.close()


def _drop_own_webhook(secret: str, client: httpx.Client) -> bool:
    """Remove the webhook this app set for its alert buttons (the next alert sets it again).
    One set by another app is left alone."""
    try:
        info = client.get(f"{TELEGRAM_API}/bot{secret}/getWebhookInfo").json()
        if WEBHOOK_PATH not in ((info.get("result") or {}).get("url") or ""):
            return False
        return client.post(f"{TELEGRAM_API}/bot{secret}/deleteWebhook").status_code == 200
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def find_telegram_chat_id(
    secret: str | None, timeout: float, client: httpx.Client | None = None
) -> tuple[str | None, CheckResult]:
    """Look at the bot's recent messages for the chat that sent /start."""
    if not secret:
        return None, CheckResult(ok=False, message="Fill in the bot token first.")
    own = client is None
    client = client or httpx.Client(timeout=timeout)
    try:
        try:
            resp = client.get(
                f"{TELEGRAM_API}/bot{secret}/getUpdates", params={"allowed_updates": '["message"]'}
            )
        except httpx.HTTPError as exc:
            return None, CheckResult(ok=False, message="Couldn't reach Telegram.", detail=str(exc))
        if resp.status_code in (401, 404):
            return None, CheckResult(
                ok=False, message="Telegram rejected the bot token.", detail=_telegram_error(resp)
            )
        if resp.status_code == 409 and _drop_own_webhook(secret, client):
            return None, CheckResult(
                ok=False, message="Send /start to your bot in Telegram, then press this again."
            )
        if resp.status_code == 409:
            return None, CheckResult(
                ok=False,
                message="This bot has a webhook set, so its "
                "messages can't be read here. Delete the webhook or use a "
                "new bot.",
                detail=_telegram_error(resp),
            )
        if resp.status_code != 200:
            return None, CheckResult(
                ok=False, message="Telegram returned an error.", detail=_telegram_error(resp)
            )
        for update in reversed(resp.json().get("result", [])):
            chat = (update.get("message") or {}).get("chat") or {}
            if chat.get("type") == "private" and chat.get("id") is not None:
                name = chat.get("username") or chat.get("first_name") or "you"
                return str(chat["id"]), CheckResult(ok=True, message=f"Found the chat with {name}.")
        return None, CheckResult(
            ok=False,
            message="No messages yet. Open your bot in Telegram, send /start, then try again.",
        )
    finally:
        if own:
            client.close()


# --- Hosted LLM ----------------------------------------------------------------


def test_llm(
    settings: dict, secret: str | None, timeout: float, client: httpx.Client | None = None
) -> CheckResult:
    """Check an OpenAI-compatible API (Groq, Gemini, OpenRouter...) accepts the key and
    serves the chosen model, by listing its models. Costs no tokens."""
    base = (settings.get("base_url") or "").rstrip("/")
    model = settings.get("model") or ""
    if err := _missing({"API URL": base, "model": model, "API key": secret}):
        return err
    own = client is None
    client = client or httpx.Client(timeout=timeout)
    try:
        try:
            resp = client.get(f"{base}/models", headers={"Authorization": f"Bearer {secret}"})
        except httpx.HTTPError as exc:
            return CheckResult(
                ok=False,
                message=f"Can't reach {base}. Check the API URL.",
                detail=str(exc),
            )
        if resp.status_code in (401, 403):
            return CheckResult(
                ok=False,
                message="The provider rejected the API key. Copy it again from its console.",
                detail=resp.text[:300],
            )
        if resp.status_code != 200:
            return CheckResult(
                ok=False,
                message=f"{base} answered with HTTP {resp.status_code}. Check the API URL; "
                "it usually ends in /v1.",
                detail=resp.text[:300],
            )
        try:
            ids = [m.get("id", "") for m in resp.json().get("data", [])]
        except ValueError:
            return CheckResult(
                ok=False,
                message=f"{base} didn't answer like an OpenAI-compatible API.",
                detail=resp.text[:300],
            )
        # Gemini lists ids as "models/<name>".
        if model in ids or f"models/{model}" in ids:
            return CheckResult(ok=True, message=f"API key works and {model} is available.")
        have = ", ".join(sorted(ids)[:20]) if ids else "none"
        return CheckResult(
            ok=False,
            message=f"API key works, but {model} isn't offered. Pick a model from the list.",
            detail=f"Models available: {have}",
        )
    finally:
        if own:
            client.close()


def test_job_search(
    kind: str, settings: dict, secret: str | None, timeout: float, country: str = "in",
    client: httpx.Client | None = None,
) -> CheckResult:  # fmt: skip
    """Run one small search with the key, which uses one request of the day's allowance."""
    from app.discovery import feeds

    if kind == "adzuna":
        app_id = str(settings.get("app_id") or "").strip()
        if err := _missing({"app ID": app_id, "app key": secret}):
            return err
    elif err := _missing({"API key": secret}):
        return err
    own = client is None
    client = client or httpx.Client(timeout=timeout, follow_redirects=True)
    q = feeds.Query("software engineer", "", country)
    try:
        if kind == "adzuna":
            jobs = feeds.adzuna_search(q, app_id, secret or "", client)
        else:
            jobs = feeds.jooble_search(q, secret or "", str(settings.get("host") or ""), client)
    except feeds.FeedError as exc:
        return CheckResult(ok=False, message=str(exc))
    finally:
        if own:
            client.close()
    name = "Adzuna" if kind == "adzuna" else "Jooble"
    return CheckResult(
        ok=True,
        message=f"{name} key works: a test search found {len(jobs)} jobs. The app searches it "
        "once a day with your target roles and locations.",
    )
