"""Sending messages: email over SMTP from the job Gmail, and Telegram through the user's bot
(NOT-2). Connection settings come from the Setup screen."""

import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.connections import TELEGRAM_API
from app.models import Credential
from app.security import EncryptionKeyMissing, decrypt_secret

TELEGRAM_LIMIT = 4096


@dataclass
class Sent:
    channel: str  # email / telegram
    ok: bool
    message: str


def _row(db: Session, user_id: int, kind: str) -> Credential | None:
    return db.scalar(
        select(Credential).where(Credential.user_id == user_id, Credential.kind == kind)
    )


def _cred(db: Session, user_id: int, kind: str, settings: Settings) -> tuple[dict, str | None]:
    cred = _row(db, user_id, kind)
    if cred is None:
        return {}, None
    secret = None
    if cred.secret_encrypted:
        try:
            secret = decrypt_secret(cred.secret_encrypted, settings)
        except EncryptionKeyMissing:
            secret = None
    return dict(cred.settings or {}), secret


def email_ready(db: Session, user_id: int) -> bool:
    cred = _row(db, user_id, "smtp")
    conf = (cred.settings or {}) if cred else {}
    return bool(cred and cred.secret_encrypted and conf.get("username") and conf.get("host"))


def telegram_ready(db: Session, user_id: int) -> bool:
    cred = _row(db, user_id, "telegram")
    return bool(cred and cred.secret_encrypted and (cred.settings or {}).get("chat_id"))


def send_email(
    db: Session, user_id: int, subject: str, text: str, html: str, settings: Settings
) -> Sent:
    """Send from the job Gmail to itself: the digest lands in the inbox it was set up for."""
    conf, secret = _cred(db, user_id, "smtp", settings)
    user = conf.get("username")
    if not (user and secret and conf.get("host")):
        return Sent("email", False, "Email isn't set up: add SMTP on the Setup screen.")
    host, port = conf["host"], int(conf.get("port") or 465)
    msg = EmailMessage()
    msg["From"] = f"{conf.get('from_name') or 'EmployExpress'} <{user}>"
    msg["To"] = user
    msg["Subject"] = subject
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    timeout = settings.connection_timeout * 3
    try:
        if port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=timeout)
        else:
            server = smtplib.SMTP(host, port, timeout=timeout)
            server.starttls(context=ssl.create_default_context())
        try:
            server.login(user, secret)
            server.send_message(msg)
        finally:
            try:
                server.quit()
            except Exception:  # noqa: BLE001
                pass
    except smtplib.SMTPAuthenticationError:
        return Sent("email", False, "Gmail rejected the app password. Test SMTP on Setup.")
    except (OSError, smtplib.SMTPException) as exc:
        return Sent("email", False, f"Sending the email failed: {exc}"[:300])
    return Sent("email", True, f"Emailed {user}")


def split_message(text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    """Telegram takes up to 4,096 characters a message: split between blocks."""
    parts: list[str] = []
    current = ""
    for block in text.split("\n\n"):
        candidate = f"{current}\n\n{block}" if current else block
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            parts.append(current)
        while len(block) > limit:
            parts.append(block[:limit])
            block = block[limit:]
        current = block
    if current:
        parts.append(current)
    return parts


def send_telegram(
    db: Session,
    user_id: int,
    html_text: str,
    settings: Settings,
    client: httpx.Client | None = None,
    buttons: list | None = None,
    silent: bool = False,
) -> Sent:
    """Send an HTML-formatted message through the user's bot; the Telegram app gives the push.
    `buttons` are inline keyboard rows under the (last) message; `silent` skips the sound."""
    conf, secret = _cred(db, user_id, "telegram", settings)
    chat_id = conf.get("chat_id")
    if not (chat_id and secret):
        return Sent("telegram", False, "Telegram isn't set up: connect your bot on Setup.")
    own = client is None
    client = client or httpx.Client(timeout=settings.connection_timeout * 2)
    try:
        parts = split_message(html_text)
        for n, part in enumerate(parts, 1):
            body: dict = {
                "chat_id": chat_id,
                "text": part,
                "parse_mode": "HTML",
                "link_preview_options": {"is_disabled": True},
            }
            if silent:
                body["disable_notification"] = True
            if buttons and n == len(parts):
                body["reply_markup"] = {"inline_keyboard": buttons}
            try:
                resp = client.post(f"{TELEGRAM_API}/bot{secret}/sendMessage", json=body)
            except httpx.HTTPError as exc:
                return Sent("telegram", False, f"Couldn't reach Telegram: {exc}"[:300])
            if resp.status_code != 200:
                try:
                    desc = resp.json().get("description", resp.text)
                except ValueError:
                    desc = resp.text
                return Sent("telegram", False, f"Telegram refused the message: {desc}"[:300])
    finally:
        if own:
            client.close()
    return Sent("telegram", True, "Sent on Telegram")
