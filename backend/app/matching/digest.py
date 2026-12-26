"""The daily digest (NOT-1, NOT-2, NOT-4): the best new matches, by email and Telegram.

The hourly `tick` sends each user's digest on the first run after their digest time, in their
timezone. A digest missed (the service was down, or the time fell between runs) goes out on the
next run, once. Each job is sent in one digest only.
"""

import html
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import coach, notify
from app.config import Settings
from app.discovery.store import now_utc
from app.matching.score import NOT_CHECKED
from app.models import Company, Job, Match, MatchState, Preference, User
from app.tracking import run as tracking
from app.tracking import states

# Jobs whose requirements aren't known go in a small group of their own, not among the matches.
NOT_CHECKED_MAX = 5
# How long the AI gets to read a full description before the job is listed there instead.
READ_WITHIN = timedelta(days=2)

MODES = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site"}


@dataclass
class Digest:
    subject: str
    text: str
    html: str
    telegram: str
    match_ids: list[int] = field(default_factory=list)
    unchecked_ids: list[int] = field(default_factory=list)  # the "Not checked" group
    more: int = 0
    coach_note: str = ""  # a reminder to re-upload the LinkedIn profile (COACH-6)
    # Status changes, replies, follow-ups and interviews from the tracker (Milestone 6).
    applications: tracking.Section | None = None


def tz_for(user: User, settings: Settings) -> ZoneInfo:
    for name in (user.timezone, settings.timezone, "UTC"):
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            continue
    return ZoneInfo("UTC")


def slot(pref: Preference, local: datetime) -> datetime:
    """The latest digest time at or before `local`: today's, or yesterday's if it's earlier."""
    hh, mm = (int(x) for x in (pref.digest_time or "08:00").split(":"))
    at = datetime.combine(local.date(), time(hh, mm), tzinfo=local.tzinfo)
    return at if at <= local else at - timedelta(days=1)


def due(user: User, pref: Preference, state: MatchState | None, settings: Settings, now=None):
    """The digest's date when one is due now, else None."""
    if not (pref.notify_email or pref.notify_telegram):
        return None
    local = (now or now_utc()).astimezone(tz_for(user, settings))
    day = slot(pref, local).date().isoformat()
    if state is not None and state.digest_date >= day:
        return None
    return day


def _open(user_id: int):
    return (
        select(Match, Job, Company)
        .join(Job, Job.id == Match.job_id)
        .join(Company, Company.id == Job.company_id)
        .where(
            Match.user_id == user_id,
            Match.status.in_(("new", "shown")),
            Match.filtered.is_(False),
            Match.digested_at.is_(None),
            Job.closed_at.is_(None),
            ~states.applied_to(user_id),
        )
    )


def _pick(db: Session, user_id: int, pref: Preference):
    base = _open(user_id).where(Match.checked, Match.score >= pref.score_threshold)
    rows = db.execute(
        base.order_by(Match.score.desc(), Match.bonus.desc(), Job.first_seen.desc()).limit(
            pref.digest_size
        )
    ).all()
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    return rows, max(total - len(rows), 0)


def _pick_unchecked(db: Session, user_id: int):
    """The newest jobs with an exact title (only those reach NOT_CHECKED) that can't be checked:
    a snippet, no requirements stated, or a description the AI didn't get to in time."""
    return db.execute(
        _open(user_id)
        .where(
            Match.checked.is_(False),
            Match.unchecked_sent_at.is_(None),
            Match.score >= NOT_CHECKED,
            or_(
                Job.partial,
                Match.score_source == "ai",
                Match.created_at < now_utc() - READ_WITHIN,
            ),
        )
        .order_by(Match.bonus.desc(), Job.first_seen.desc())
        .limit(NOT_CHECKED_MAX)
    ).all()


def _reasons(match: Match) -> list[tuple[bool, str]]:
    # The location is on its own line already.
    reasons = [r for r in match.reasons or [] if r.get("kind") not in ("filter", "place")]
    good = [(True, r["text"]) for r in reasons if r.get("good")][:2]
    bad = [(False, r["text"]) for r in reasons if not r.get("good")][:1]
    return good + bad


def _where(job: Job) -> str:
    parts = [job.location] if job.location else []
    if job.work_mode and job.work_mode not in (job.location or "").lower():
        parts.append(MODES.get(job.work_mode, job.work_mode))
    return " · ".join(parts)


def build(db: Session, user: User, pref: Preference, settings: Settings) -> Digest:
    rows, more = _pick(db, user.id, pref)
    unchecked = _pick_unchecked(db, user.id)
    app = settings.app_url.rstrip("/")
    inbox = f"{app}/jobs" if app else ""
    tz = tz_for(user, settings)
    today = now_utc().astimezone(tz).strftime("%a %d %b")
    state = db.get(MatchState, user.id)
    apps = _tracking(db, user, state, tz)
    n = len(rows)
    if n:
        subject = f"EmployExpress: {n} new job {'match' if n == 1 else 'matches'} ({today})"
        heading = f"{n} new {'match' if n == 1 else 'matches'} scoring {pref.score_threshold}+"
    else:
        found = db.scalar(
            select(func.count())
            .select_from(Match)
            .where(Match.user_id == user.id, Match.created_at >= now_utc() - timedelta(days=1))
        )
        subject = f"EmployExpress: no new matches ({today})"
        if apps is not None and not apps.empty:
            subject = f"EmployExpress: application updates ({today})"
        elif unchecked:
            subject = f"EmployExpress: {len(unchecked)} to check yourself ({today})"
        heading = (
            f"No new matches scoring {pref.score_threshold}+ today. "
            f"{found} new {'job was' if found == 1 else 'jobs were'} found in the last day."
        )

    text = [heading, ""]
    tg = [f"<b>EmployExpress</b> · {html.escape(today)}", html.escape(heading)]
    rows_html = []
    for match, job, company in rows:
        where = _where(job)
        reasons = _reasons(match)
        text.append(f"{match.score}  {job.title} at {company.name}")
        if where:
            text.append(f"    {where}")
        text += [f"    {'+' if ok else '-'} {t}" for ok, t in reasons]
        if job.url:
            text.append(f"    {job.url}")
        text.append("")

        title = html.escape(job.title)
        link = f'<a href="{html.escape(job.url)}">{title}</a>' if job.url else title
        lines = [f"<b>{match.score}</b> · {link} at {html.escape(company.name)}"]
        if where:
            lines.append(html.escape(where))
        lines += [f"{'✅' if ok else '⚠️'} {html.escape(t)}" for ok, t in reasons]
        tg.append("\n".join(lines))

        rows_html.append(
            "<tr><td style='padding:10px 12px 10px 0;vertical-align:top;font-size:20px;"
            f"font-weight:700;color:#0b6e4f'>{match.score}</td><td style='padding:10px 0'>"
            f"<div style='font-size:15px;font-weight:600'>{link}</div>"
            f"<div style='color:#555'>{html.escape(company.name)}"
            f"{' · ' + html.escape(where) if where else ''}</div>"
            + "".join(
                f"<div style='color:{'#0b6e4f' if ok else '#9a5b00'};font-size:13px'>"
                f"{'✓' if ok else '!'} {html.escape(t)}</div>"
                for ok, t in reasons
            )
            + "</td></tr>"
        )
    tail = ""
    if more:
        tail = f"{more} more {'match is' if more == 1 else 'matches are'} waiting in your inbox."
    if tail:
        text.append(tail)
        tg.append(html.escape(tail))
    un_text, un_tg, un_html = _render_unchecked(unchecked)
    text += un_text
    tg += un_tg
    if inbox:
        text.append(f"Open your inbox: {inbox}")
        tg.append(f'<a href="{html.escape(inbox)}">Open your inbox</a>')
    apps_text, apps_tg, apps_html = tracking.render(apps, app) if apps else ([], [], "")
    text += apps_text
    tg += apps_tg
    note = _coach_note(db, user)
    coach_html = ""
    if note:
        link = f"{app}/coach" if app else ""
        text += ["", "LinkedIn: " + note + (f" {link}" if link else "")]
        tg.append(
            "💼 "
            + html.escape(note)
            + (f' <a href="{html.escape(link)}">Open the coach</a>' if link else "")
        )
        coach_html = (
            "<p style='border-top:1px solid #eee;padding-top:10px'>💼 "
            + html.escape(note)
            + (f" <a href='{html.escape(link)}'>Open the coach</a>" if link else "")
            + "</p>"
        )
    body = (
        "<div style='font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;"
        "max-width:640px;color:#1a1a1a'>"
        f"<h2 style='font-size:18px;margin:0 0 8px'>{html.escape(heading)}</h2>"
        f"<table style='border-collapse:collapse'>{''.join(rows_html)}</table>"
        + (f"<p style='color:#555'>{html.escape(tail)}</p>" if tail else "")
        + un_html
        + (f"<p><a href='{html.escape(inbox)}'>Open your inbox</a></p>" if inbox else "")
        + apps_html
        + coach_html
        + "<p style='color:#888;font-size:12px'>Sent by EmployExpress. Change the time, size "
        "and minimum score under Preferences.</p></div>"
    )
    return Digest(
        subject=subject,
        text="\n".join(text).strip() + "\n",
        html=body,
        telegram="\n\n".join(tg),
        match_ids=[m.id for m, _, _ in rows],
        unchecked_ids=[m.id for m, _, _ in unchecked],
        more=more,
        coach_note=note,
        applications=apps,
    )


def _render_unchecked(rows) -> tuple[list[str], list[str], str]:
    """The "Not checked" group as (text lines, Telegram parts, HTML)."""
    if not rows:
        return [], [], ""
    title = "Not checked"
    why = "The title fits, but what these jobs require isn't known. Open them to see."
    text, tg, items = [title, why], [f"<b>{title}</b>\n{why}"], []
    for _, job, company in rows:
        where = _where(job)
        text.append(f"  {job.title} at {company.name}{' · ' + where if where else ''}")
        if job.url:
            text.append(f"    {job.url}")
        name = html.escape(job.title)
        link = f'<a href="{html.escape(job.url)}">{name}</a>' if job.url else name
        line = f"{link} at {html.escape(company.name)}"
        line += f" · {html.escape(where)}" if where else ""
        tg.append(line)
        items.append(f"<li style='padding:3px 0'>{line}</li>")
    block = (
        "<div style='border-top:1px solid #eee;padding-top:10px'>"
        f"<div style='font-weight:600'>{title}</div><div style='color:#555'>{why}</div>"
        f"<ul style='padding-left:18px'>{''.join(items)}</ul></div>"
    )
    return [*text, ""], tg, block


def _tracking(db: Session, user: User, state: MatchState | None, tz) -> "tracking.Section | None":
    try:
        return tracking.section(db, user, state.digest_sent_at if state else None, tz)
    except Exception:  # noqa: BLE001  the applications section never stops the digest
        return None


def _coach_note(db: Session, user: User) -> str:
    state = db.get(MatchState, user.id)
    try:
        return coach.reminder(db, user, state.coach_reminded_at if state else None)
    except Exception:  # noqa: BLE001  a reminder never stops the digest
        return ""


def deliver(
    db: Session, user: User, pref: Preference, digest: Digest, settings: Settings
) -> list[notify.Sent]:
    """Send on each channel the user turned on (NOT-4)."""
    sent = []
    if pref.notify_email:
        mail = notify.send_email(db, user.id, digest.subject, digest.text, digest.html, settings)
        sent.append(mail)
    if pref.notify_telegram:
        sent.append(notify.send_telegram(db, user.id, digest.telegram, settings))
    return sent


def summary(sent: list[notify.Sent]) -> str:
    if not sent:
        return "Both channels are off in Preferences."
    return " ".join(s.message.rstrip(".") + "." for s in sent)


def send_for(db: Session, user: User, settings: Settings, day: str) -> dict:
    """Build, send and record one user's scheduled digest."""
    pref = db.get(Preference, user.id) or Preference(user_id=user.id)
    state = db.get(MatchState, user.id)
    if state is None:
        state = MatchState(user_id=user.id, profile_sig="", digest_date="", digest_message="")
        db.add(state)
    digest = build(db, user, pref, settings)
    sent = deliver(db, user, pref, digest, settings)
    ok = any(s.ok for s in sent)
    now = now_utc()
    if ok:
        for match in db.scalars(select(Match).where(Match.id.in_(digest.match_ids))):
            match.digested_at = now
        for match in db.scalars(select(Match).where(Match.id.in_(digest.unchecked_ids))):
            match.unchecked_sent_at = now
        if digest.coach_note:
            state.coach_reminded_at = now
        if digest.applications is not None:
            tracking.mark_reminded(db, user, digest.applications, now)
    state.digest_date = day
    state.digest_sent_at = now
    state.digest_ok = ok
    state.digest_message = summary(sent)[:500]
    db.commit()
    jobs = len(digest.match_ids) + len(digest.unchecked_ids)
    return {"ok": ok, "jobs": jobs if ok else 0, "message": state.digest_message}


def run_all(db: Session, settings: Settings, now: datetime | None = None) -> dict:
    """Send every digest that is due. Called by the hourly tick."""
    results: dict = {}
    for user in db.scalars(select(User)).all():
        pref = db.get(Preference, user.id)
        if pref is None:
            continue
        day = due(user, pref, db.get(MatchState, user.id), settings, now)
        if day is None:
            continue
        try:
            results[user.id] = send_for(db, user, settings, day)
        except Exception as exc:  # noqa: BLE001  one user's digest never stops the others
            db.rollback()
            results[user.id] = {"ok": False, "jobs": 0, "message": f"Digest failed: {exc}"}
    return results
