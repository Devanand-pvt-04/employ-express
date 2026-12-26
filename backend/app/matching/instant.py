"""An instant Telegram message for each strong new match (NOT-5), sent by the hourly run after
scoring. The daily digest still lists the job unless it was saved or dismissed by then."""

import html
from datetime import datetime, timedelta

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import notify, telegram_bot
from app.config import Settings
from app.discovery.store import now_utc
from app.matching import digest
from app.models import Application, Company, Job, Match, Preference, User

NEW_WITHIN = timedelta(days=2)  # older jobs (a rescore, a raised score) aren't news
MAX_PER_RUN = 3
MAX_PER_DAY = 10  # the rest wait for the digest
QUIET_FROM, QUIET_TO = 22, 8  # local hours: sent without a sound


def _strong(db: Session, user_id: int, pref: Preference, now: datetime, limit: int):
    applied = (
        select(Application.id)
        .where(Application.user_id == user_id, Application.job_id == Match.job_id)
        .exists()
    )
    return db.execute(
        select(Match, Job, Company)
        .join(Job, Job.id == Match.job_id)
        .join(Company, Company.id == Job.company_id)
        .where(
            Match.user_id == user_id,
            Match.status == "new",
            Match.filtered.is_(False),
            Match.checked,
            Match.score >= pref.alert_threshold,
            Match.alerted_at.is_(None),
            Match.digested_at.is_(None),
            Match.created_at >= now - NEW_WITHIN,
            Job.closed_at.is_(None),
            ~applied,
        )
        .order_by(Match.score.desc(), Match.bonus.desc(), Job.first_seen.desc())
        .limit(limit)
    ).all()


def message(match: Match, job: Job, company: Company) -> str:
    lines = [f"🎯 <b>{match.score}</b> · {html.escape(job.title)} at {html.escape(company.name)}"]
    if where := digest._where(job):
        lines.append(html.escape(where))
    lines += [f"{'✅' if ok else '⚠️'} {html.escape(t)}" for ok, t in digest._reasons(match)]
    return "\n".join(lines)


def send_for(
    db: Session,
    user: User,
    pref: Preference,
    settings: Settings,
    api_url: str | None,
    client: httpx.Client,
    now: datetime,
) -> int:
    sent_today = db.scalar(
        select(func.count(Match.id)).where(
            Match.user_id == user.id, Match.alerted_at >= now - timedelta(days=1)
        )
    )
    room = min(MAX_PER_RUN, MAX_PER_DAY - (sent_today or 0))
    rows = _strong(db, user.id, pref, now, room) if room > 0 else []
    if not rows:
        return 0
    buttons = telegram_bot.connect(db, user.id, api_url, settings, client)
    hour = now.astimezone(digest.tz_for(user, settings)).hour
    n = 0
    for match, job, company in rows:
        result = notify.send_telegram(
            db,
            user.id,
            message(match, job, company),
            settings,
            client=client,
            buttons=telegram_bot.keyboard(match, job)[0 if buttons else 1 :],
            silent=hour >= QUIET_FROM or hour < QUIET_TO,
        )
        if not result.ok:
            break  # try again next hour
        match.alerted_at = now
        db.commit()
        n += 1
    return n


def run_all(
    db: Session,
    settings: Settings,
    api_url: str | None = None,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> dict[int, int]:
    """Send every user's strong new matches. Returns {user id: how many}."""
    now = now or now_utc()
    own = client is None
    client = client or httpx.Client(timeout=settings.connection_timeout * 2)
    out: dict[int, int] = {}
    try:
        for user in db.scalars(select(User)).all():
            pref = db.get(Preference, user.id)
            if pref is None or not (pref.notify_matches and pref.notify_telegram):
                continue
            if not notify.telegram_ready(db, user.id):
                continue
            if n := send_for(db, user, pref, settings, api_url, client, now):
                out[user.id] = n
    finally:
        if own:
            client.close()
    return out
