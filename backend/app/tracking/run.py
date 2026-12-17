"""The tracking part of the hourly `tick`: ghosting (TRK-4) and instant alerts for interview
invites and offers (NOT-3). Also what the daily digest says about applications (NOT-1)."""

import html
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import notify
from app.config import Settings
from app.discovery.store import aware, now_utc
from app.models import Application, ApplicationEvent, Company, Job, Preference, User
from app.tracking import states

log = logging.getLogger("employexpress.tracking")

ALERT_KINDS = ("interview", "offer")
ALERT_WITHIN = timedelta(days=2)  # older emails (a first inbox read) aren't news


def ghost(db: Session, now: datetime | None = None) -> int:
    """Applied jobs with no reply for the user's ghosting period become Ghosted (TRK-4)."""
    now = now or now_utc()
    moved = 0
    rows = db.execute(
        select(Application, Preference)
        .outerjoin(Preference, Preference.user_id == Application.user_id)
        .where(Application.state == "applied")
    ).all()
    for app, pref in rows:
        days = pref.ghosted_after_days if pref else 21
        since = app.last_event_at or app.applied_at or app.created_at
        if since and aware(since) <= now - timedelta(days=days):
            states.move(db, app, "ghosted", source="auto", pref=pref, at=now)
            moved += 1
    db.commit()
    return moved


def _job_line(db: Session, app_id: int | None) -> tuple[str, str]:
    """("Backend Engineer at Acme", url) for an application."""
    if app_id is None:
        return "", ""
    row = db.execute(
        select(Job, Company)
        .join(Application, Application.job_id == Job.id)
        .join(Company, Company.id == Job.company_id)
        .where(Application.id == app_id)
    ).first()
    return (f"{row[0].title} at {row[1].name}", row[0].url) if row else ("", "")


def instant_alerts(db: Session, settings: Settings, now: datetime | None = None) -> dict:
    """One Telegram message per user for new interview invites and offers (NOT-3)."""
    now = now or now_utc()
    events = db.scalars(
        select(ApplicationEvent).where(
            ApplicationEvent.kind == "email",
            ApplicationEvent.classification.in_(ALERT_KINDS),
            ApplicationEvent.alerted_at.is_(None),
            ApplicationEvent.resolution != "ignored",
            ApplicationEvent.created_at >= now - ALERT_WITHIN,
        )
    ).all()
    by_user: dict[int, list[ApplicationEvent]] = {}
    for e in events:
        by_user.setdefault(e.user_id, []).append(e)
    app_url = settings.app_url.rstrip("/")
    results: dict = {}
    for user_id, evs in by_user.items():
        pref = db.get(Preference, user_id)
        if pref is None or not (pref.notify_instant and pref.notify_telegram):
            for e in evs:
                e.alerted_at = now  # off: don't send these later when it's turned on
            continue
        lines = []
        for e in evs:
            what, _ = _job_line(db, e.application_id)
            icon = "🎉" if e.classification == "offer" else "📅"
            label = "Offer" if e.classification == "offer" else "Interview invite"
            line = f"{icon} <b>{label}</b>"
            line += (
                f": {html.escape(what)}"
                if what
                else f" (not linked yet): {html.escape(e.email_from)}"
            )
            line += f"\n<i>{html.escape(e.email_subject)}</i>"
            if e.needs_review:
                line += "\nWaiting for you in the review queue."
            lines.append(line)
        if app_url:
            lines.append(f'<a href="{html.escape(app_url)}/tracker">Open the tracker</a>')
        sent = notify.send_telegram(db, user_id, "\n\n".join(lines), settings)
        if sent.ok:
            for e in evs:
                e.alerted_at = now
        results[user_id] = sent.message
    db.commit()
    return results


def tick(db: Session, settings: Settings) -> dict:
    out: dict = {}
    try:
        out["ghosted"] = ghost(db)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.exception("Ghosting failed")
        out["error"] = f"ghosting: {exc}"
    try:
        out["alerts"] = instant_alerts(db, settings)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.exception("Instant alerts failed")
        out["error"] = f"alerts: {exc}"
    return out


# --- the digest's applications section (NOT-1) ----------------------------------------------


@dataclass
class Section:
    changes: list[str] = field(
        default_factory=list
    )  # "Backend Engineer at Acme: Applied → Interview"
    replies: list[str] = field(default_factory=list)
    follow_ups: list[str] = field(default_factory=list)
    interviews: list[str] = field(default_factory=list)
    review: int = 0
    follow_up_ids: list[int] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (
            self.changes or self.replies or self.follow_ups or self.interviews or self.review
        )


def section(db: Session, user: User, since: datetime | None, tz, now: datetime | None = None):
    """What changed in the user's applications since the last digest, what needs them, and
    interviews in the next two days."""
    now = now or now_utc()
    since = since or now - timedelta(days=1)
    out = Section()
    events = db.scalars(
        select(ApplicationEvent)
        .where(
            ApplicationEvent.user_id == user.id,
            ApplicationEvent.created_at > since,
            ApplicationEvent.application_id.is_not(None),
            or_(
                ApplicationEvent.kind == "status_change",
                ApplicationEvent.kind == "email",
            ),
        )
        .order_by(ApplicationEvent.created_at)
    ).all()
    for e in events:
        what, _ = _job_line(db, e.application_id)
        if e.kind == "status_change" and e.source != "user":
            why = "no reply" if e.source == "auto" else "from an email"
            out.changes.append(
                f"{what}: {states.LABELS.get(e.from_state, e.from_state)} → "
                f"{states.LABELS.get(e.to_state, e.to_state)} ({why})"
            )
        elif e.kind == "email" and e.classification == "other" and not e.needs_review:
            out.replies.append(f"{what}: {e.email_subject or '(no subject)'}")
    out.review = (
        db.scalar(
            select(func.count())
            .select_from(ApplicationEvent)
            .where(
                ApplicationEvent.user_id == user.id,
                ApplicationEvent.needs_review.is_(True),
                ApplicationEvent.resolution == "",
            )
        )
        or 0
    )
    apps = db.execute(
        select(Application, Job, Company)
        .join(Job, Job.id == Application.job_id)
        .join(Company, Company.id == Job.company_id)
        .where(Application.user_id == user.id, Application.state.in_(states.WAITING))
    ).all()
    soon = now + timedelta(days=2)
    for app, job, company in apps:
        what = f"{job.title} at {company.name}"
        due = aware(app.follow_up_at) if app.follow_up_at else None
        reminded = aware(app.reminded_at) if app.reminded_at else None
        if due and due <= now and (reminded is None or reminded < due):
            applied = aware(app.applied_at) if app.applied_at else None
            days = (now - applied).days if applied else None
            out.follow_ups.append(what + (f" (applied {days} days ago)" if days else ""))
            out.follow_up_ids.append(app.id)
        for iv in app.interviews or []:
            try:
                at = aware(datetime.fromisoformat(str(iv.get("at"))))
            except (TypeError, ValueError):
                continue
            if now <= at <= soon:
                title = iv.get("title") or "Interview"
                out.interviews.append(
                    f"{at.astimezone(tz).strftime('%a %d %b, %I:%M %p')}: {title}, {what}"
                )
    return out


def mark_reminded(db: Session, user: User, sec: Section, now: datetime | None = None) -> None:
    """The digest went out with these follow-ups: record a reminder on each timeline."""
    now = now or now_utc()
    for app in db.scalars(select(Application).where(Application.id.in_(sec.follow_up_ids))):
        app.reminded_at = now
        db.add(
            ApplicationEvent(
                user_id=user.id,
                application_id=app.id,
                kind="reminder",
                source="auto",
                created_at=now,
            )
        )


def render(sec: Section, app_url: str) -> tuple[list[str], list[str], str]:
    """The section as (text lines, Telegram blocks, HTML)."""
    if sec.empty:
        return [], [], ""
    link = f"{app_url}/tracker" if app_url else ""
    groups = [
        ("Status changes", sec.changes),
        ("Replies", sec.replies),
        ("Interviews in the next 2 days", sec.interviews),
        ("Time to follow up", sec.follow_ups),
    ]
    text = ["", "Your applications"]
    tg = ["<b>Your applications</b>"]
    parts = ["<h3 style='font-size:16px;margin:18px 0 6px'>Your applications</h3>"]
    for title, items in groups:
        if not items:
            continue
        text.append(f"{title}:")
        text += [f"  - {i}" for i in items]
        tg.append(f"<i>{title}</i>\n" + "\n".join(f"• {html.escape(i)}" for i in items))
        parts.append(
            f"<div style='font-weight:600;margin-top:8px'>{title}</div><ul style='margin:4px 0'>"
            + "".join(f"<li>{html.escape(i)}</li>" for i in items)
            + "</ul>"
        )
    if sec.review:
        msg = (
            f"{sec.review} {'email waits' if sec.review == 1 else 'emails wait'} "
            "for you in the review queue."
        )
        text.append(msg + (f" {app_url}/review" if app_url else ""))
        tg.append(html.escape(msg))
        parts.append(f"<p>{html.escape(msg)}</p>")
    if link:
        text.append(f"Open the tracker: {link}")
        tg.append(f'<a href="{html.escape(link)}">Open the tracker</a>')
        parts.append(f"<p><a href='{html.escape(link)}'>Open the tracker</a></p>")
    return text, tg, "".join(parts)
