"""Emails about applications, from the job inbox (TRK-2, TRK-3).

The hourly inbox read (app/discovery/run.py) hands every email that isn't a job alert to
`handle`. An email that clearly moves an application forward does so on its own when the user
allows it; one the app isn't sure about, or can't place, waits in the review queue. A reply
that changes nothing (a recruiter asking for a notice period) still lands on the application's
timeline, and counts as hearing back.
"""

import email
import email.policy
import logging
from datetime import UTC, datetime
from email.utils import getaddresses, parsedate_to_datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import llm
from app.discovery.alerts import _bodies, forwarded
from app.discovery.store import now_utc
from app.discovery.text import clip, html_to_text
from app.models import (
    Application,
    ApplicationEvent,
    Company,
    Credential,
    Job,
    Preference,
    User,
)
from app.tracking import states
from app.tracking.classify import RULE_SURE, Email, Target, Verdict, classify

log = logging.getLogger("employexpress.tracking")

# Below this the app never moves a status on its own (TRK-3).
AUTO_MOVE_AT = 0.85
_NO_REPLY = ("noreply", "no-reply", "donotreply", "do-not-reply", "notifications", "mailer")


def parse(raw: bytes) -> Email:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    (name, addr), *_ = getaddresses([str(msg.get("From") or "")]) or [("", "")]
    html_body, plain = _bodies(msg)
    text = plain.strip() or html_to_text(html_body)
    mail = Email(
        msg_id=str(msg.get("Message-ID") or "").strip()[:300],
        sender=addr.lower(),
        sender_name=name,
        subject=str(msg.get("Subject") or "")[:300],
        text=text,
    )
    # A forward reads as the original email: who sent it is what links it to a company.
    if fwd := forwarded(mail.subject, text):
        mail.sender, mail.sender_name, mail.subject = fwd.sender, fwd.sender_name, fwd.subject[:300]
    try:
        mail.sent_at = parsedate_to_datetime(str(msg.get("Date")))
    except (TypeError, ValueError, IndexError):
        mail.sent_at = None
    return mail


def targets(db: Session, user_id: int) -> list[Target]:
    """Applications an email can be about: everything past Saved."""
    rows = db.execute(
        select(Application, Job, Company)
        .join(Job, Job.id == Application.job_id)
        .join(Company, Company.id == Job.company_id)
        .where(Application.user_id == user_id, Application.state != "saved")
        .order_by(Application.last_event_at.desc())
    ).all()
    return [Target(a.id, c.name, j.title, a.state) for a, j, c in rows]


def own_address(db: Session, user_id: int) -> set[str]:
    """The job inbox's own address: digests are sent from it to itself."""
    out = set()
    for cred in db.scalars(
        select(Credential).where(
            Credential.user_id == user_id, Credential.kind.in_(("imap", "smtp"))
        )
    ):
        if u := (cred.settings or {}).get("username"):
            out.add(str(u).lower())
    return out


def _snippet(text: str) -> str:
    return clip(" ".join(text.split()), 600)


def handle(
    db: Session,
    user: User,
    raw: bytes,
    ask=None,
    apps: list[Target] | None = None,
    skip_from: set[str] | None = None,
    app_hint: int | None = None,
) -> str | None:
    """Read one email. Returns what was done: moved / review / reply, or None when the email
    isn't about an application. `app_hint` is the application the email is surely about (its
    job link points at that application's job)."""
    apps = targets(db, user.id) if apps is None else apps
    if not apps:
        return None
    mail = parse(raw)
    if not mail.sender or mail.sender in (skip_from or set()):
        return None
    if mail.subject.startswith(("EmployExpress", "[Test] EmployExpress")):
        return None
    if _seen(db, user.id, mail.msg_id):
        return None
    try:
        verdict = classify(mail, apps, ask)
    except llm.LLMError as exc:
        log.info("AI couldn't read an email: %s", exc)
        verdict = classify(mail, apps, None)
    if app_hint is not None and any(t.id == app_hint for t in apps):
        verdict.application_id, verdict.linked_sure = app_hint, True
    if verdict.kind == "other" and verdict.application_id is None:
        return None
    if verdict.kind == "other" and not verdict.linked_sure:
        return None  # a guess at an email that changes nothing isn't worth showing
    pref = db.get(Preference, user.id)
    return record(db, user, mail, verdict, pref)


def _seen(db: Session, user_id: int, msg_id: str) -> bool:
    return (
        bool(msg_id)
        and db.scalar(
            select(ApplicationEvent.id).where(
                ApplicationEvent.user_id == user_id, ApplicationEvent.email_msg_id == msg_id
            )
        )
        is not None
    )


def applied_on_site(db: Session, user: User, raw: bytes, job_ids: list[int]) -> str | None:
    """A job site confirming that the user applied there ("You applied for 1 job on 16 Dec").

    Each job it names is tracked as Applied from the email's date: a new application is
    created, and a Saved or Applying one moves on (if the user lets emails move statuses).
    When the email's jobs couldn't be read, it waits in the review queue. Returns what was
    done: applied / review, or None for an email already read."""
    mail = parse(raw)
    if _seen(db, user.id, mail.msg_id):
        return None
    pref = db.get(Preference, user.id)
    if not job_ids:
        return record(db, user, mail, Verdict("received", RULE_SURE, "rules"), pref)
    now = now_utc()
    at = mail.sent_at or now
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    at = min(at, now)
    result = "reply"
    for job_id in dict.fromkeys(job_ids):
        app = db.scalar(
            select(Application).where(Application.user_id == user.id, Application.job_id == job_id)
        )
        created = app is None
        if app is None:
            app = Application(
                user_id=user.id, job_id=job_id, state="saved", last_event_at=at, notes="",
                contacts=[], interviews=[], created_at=now,
            )  # fmt: skip
            db.add(app)
            db.flush()
        event = _email_event(user, mail, "received", RULE_SURE, "rules", "applied", now)
        event.application_id = app.id
        db.add(event)
        if states.advances(app.state, "applied"):
            # A new one is a record of what the user did, not a guess: always Applied.
            if created or (pref.auto_move_status if pref else True):
                db.flush()
                states.move(db, app, "applied", source="email", pref=pref, at=at)
                event.resolution = "auto"
                result = "applied" if result != "review" else result
            else:
                event.needs_review = True
                result = "review"
        db.flush()
    return result


def _email_event(
    user: User, mail: Email, kind: str, conf: float, by: str, suggested: str, at: datetime
) -> ApplicationEvent:
    return ApplicationEvent(
        user_id=user.id,
        kind="email",
        source="email",
        email_msg_id=mail.msg_id,
        email_from=clip(
            f"{mail.sender_name} <{mail.sender}>" if mail.sender_name else mail.sender, 320
        ),
        email_subject=clip(mail.subject, 300),
        email_snippet=_snippet(mail.text),
        email_at=mail.sent_at or at,
        classification=kind,
        confidence=round(conf, 2),
        classified_by=by,
        suggested_state=suggested,
        created_at=at,
    )


def record(db: Session, user: User, mail: Email, verdict: Verdict, pref: Preference | None) -> str:
    at: datetime = now_utc()
    app = db.get(Application, verdict.application_id) if verdict.application_id else None
    if app is not None and app.user_id != user.id:
        app = None
    suggested = states.STATE_FOR_EMAIL.get(verdict.kind, "")
    event = _email_event(user, mail, verdict.kind, verdict.confidence, verdict.by, suggested, at)
    event.application_id = app.id if app else None
    db.add(event)
    if app is None:
        event.needs_review = True  # couldn't place it
        db.flush()
        return "review"
    app.last_event_at = at
    _add_contact(app, mail)
    if app.state == "ghosted" and suggested in ("", "applied"):
        # They wrote back after all.
        db.flush()
        states.move(db, app, "applied", source="email", pref=pref, at=at)
        app.follow_up_at = None
        event.resolution = "auto"
        db.flush()
        return "moved"
    if verdict.kind == "other":
        app.follow_up_at = None  # they wrote back
        db.flush()
        return "reply"
    if not states.advances(app.state, suggested):
        # Already further along (a late "we received your application"), or closed.
        if suggested == app.state or states.RANK.get(suggested, 0) < states.RANK.get(app.state, 0):
            db.flush()
            return "reply"
        event.needs_review = True  # e.g. a rejection after an offer: the user decides
        db.flush()
        return "review"
    auto = (pref.auto_move_status if pref else True) and verdict.linked_sure
    if auto and verdict.confidence >= AUTO_MOVE_AT:
        db.flush()
        states.move(db, app, suggested, source="email", pref=pref, at=at)
        event.resolution = "auto"
        db.flush()
        return "moved"
    event.needs_review = True
    db.flush()
    return "review"


def _add_contact(app: Application, mail: Email) -> None:
    local = mail.sender.split("@", 1)[0]
    if any(tag in local for tag in _NO_REPLY):
        return
    contacts = list(app.contacts or [])
    if any((c.get("email") or "").lower() == mail.sender for c in contacts):
        return
    contacts.append({"name": mail.sender_name, "email": mail.sender, "role": ""})
    app.contacts = contacts[:20]
