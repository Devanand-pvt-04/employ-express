"""The Save and Dismiss buttons under Telegram job alerts (NOT-5).

Telegram delivers a button press to a webhook: POST /api/telegram/{user id} on this API. Each
user has their own bot, so each bot is pointed at its owner's address, with a secret only this
app and Telegram know. The address is the one Cloud Scheduler reached the hourly run at, so
there's nothing to configure.
"""

import hashlib
import hmac
import logging

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import notify
from app.config import Settings
from app.connections import TELEGRAM_API, WEBHOOK_PATH
from app.models import Job, Match

log = logging.getLogger("employexpress.telegram")

# What each button does: its code in the callback data, and the status it sets.
ACTIONS = {"s": "saved", "d": "dismissed", "u": "shown"}
_SAID = {"saved": "Saved to your tracker", "dismissed": "Dismissed", "shown": "Back in your inbox"}


def webhook_secret(user_id: int, token: str, settings: Settings) -> str:
    """The value Telegram must send with every press. It changes with the bot token."""
    key = (settings.encryption_key or settings.session_secret).encode()
    return hmac.new(key, f"telegram:{user_id}:{token}".encode(), hashlib.sha256).hexdigest()


def keyboard(match: Match, job: Job) -> list:
    if match.status == "saved":
        row = [{"text": "✓ Saved. Undo", "callback_data": f"u:{match.id}"}]
    elif match.status == "dismissed":
        row = [{"text": "✕ Dismissed. Undo", "callback_data": f"u:{match.id}"}]
    else:
        row = [
            {"text": "Save", "callback_data": f"s:{match.id}"},
            {"text": "Dismiss", "callback_data": f"d:{match.id}"},
        ]
    rows = [row]
    if (job.url or "").startswith(("https://", "http://")):
        rows.append([{"text": "Open the job", "url": job.url}])
    return rows


def _call(client: httpx.Client, token: str, method: str, body: dict) -> dict:
    """One Bot API call: its result, or {} with a log line when it fails."""
    try:
        resp = client.post(f"{TELEGRAM_API}/bot{token}/{method}", json=body)
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        log.info("Telegram %s failed: %s", method, exc.__class__.__name__)
        return {}
    if not data.get("ok"):
        log.info("Telegram %s refused: %s", method, data.get("description"))
        return {}
    result = data.get("result")
    return result if isinstance(result, dict) else {"result": result}


def connect(
    db: Session, user_id: int, api_url: str | None, settings: Settings, client: httpx.Client
) -> bool:
    """Point the user's bot at this API. False when presses can't reach it, so the alert goes
    out without buttons: no public address, or the bot already serves another app."""
    _, token = notify._cred(db, user_id, "telegram", settings)
    if not (token and api_url and api_url.startswith("https://")):
        return False
    now = _call(client, token, "getWebhookInfo", {})
    if not now or (now.get("url") and WEBHOOK_PATH not in now["url"]):
        return False
    done = _call(
        client,
        token,
        "setWebhook",
        {
            "url": f"{api_url.rstrip('/')}{WEBHOOK_PATH}{user_id}",
            "secret_token": webhook_secret(user_id, token, settings),
            "allowed_updates": ["callback_query"],
            "max_connections": 2,
        },
    )
    return bool(done.get("result"))


def authentic(db: Session, user_id: int, secret: str, settings: Settings) -> bool:
    _, token = notify._cred(db, user_id, "telegram", settings)
    if not token:
        return False
    return hmac.compare_digest(secret.encode(), webhook_secret(user_id, token, settings).encode())


def press(
    db: Session, user_id: int, update: dict, settings: Settings, client: httpx.Client
) -> str | None:
    """Handle one button press. Returns the match's new status, or None when ignored."""
    query = update.get("callback_query")
    if not isinstance(query, dict):
        return None
    conf, token = notify._cred(db, user_id, "telegram", settings)
    message = query.get("message") or {}
    chat = (message.get("chat") or {}).get("id")
    if not token or str(chat) != str(conf.get("chat_id")):
        return None
    code, _, ref = str(query.get("data") or "").partition(":")
    row = None
    if code in ACTIONS and ref.isdigit():
        row = db.execute(
            select(Match, Job)
            .join(Job, Job.id == Match.job_id)
            .where(Match.id == int(ref), Match.user_id == user_id)
        ).first()
    said = "That job is no longer in your inbox"
    if row:
        match, job = row
        match.status = ACTIONS[code]
        db.commit()
        said = _SAID[match.status]
    # Without an answer the button keeps spinning.
    _call(
        client, token, "answerCallbackQuery", {"callback_query_id": query.get("id"), "text": said}
    )
    if row and message.get("message_id"):
        _call(
            client,
            token,
            "editMessageReplyMarkup",
            {
                "chat_id": chat,
                "message_id": message["message_id"],
                "reply_markup": {"inline_keyboard": keyboard(match, job)},
            },
        )
    return match.status if row else None
