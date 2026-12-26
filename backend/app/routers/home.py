"""The Today page: what needs the user's attention now, in one request.

Each panel on the page used to be its own call (tracker summary, matching status, setup steps,
discovery status), which on Turso meant a dozen HTTP round trips before the home screen showed
anything. This endpoint reads just what the page shows.
"""

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import llm, notify
from app.config import Settings, get_settings
from app.db import get_db
from app.discovery.store import aware, now_utc
from app.matching import digest
from app.models import (
    Application,
    ApplicationEvent,
    Company,
    Credential,
    Job,
    MailCursor,
    Match,
    MatchState,
    Preference,
    SetupProgress,
    User,
)
from app.routers.discovery import _applications, _job_out, _sources
from app.schemas import (
    HomeApp,
    HomeCounts,
    HomeDigest,
    HomeInbox,
    HomeInterview,
    HomeOut,
    HomeSetup,
    JobOut,
)
from app.security import current_user
from app.setup_steps import STEPS
from app.tracking import states

router = APIRouter(prefix="/api/home", tags=["home"])

TOP_MATCHES = 5
INTERVIEW_DAYS = 14


def _parse_at(value: str) -> datetime | None:
    try:
        return aware(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except (ValueError, AttributeError, TypeError):
        return None


@router.get("", response_model=HomeOut)
def home(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    now = now_utc()
    pref = db.get(Preference, user.id) or Preference(user_id=user.id)
    threshold = pref.score_threshold if pref.score_threshold is not None else 60

    # Setup: progress on required steps, and the first one still open.
    done = {
        r.step_key: r.done
        for r in db.scalars(select(SetupProgress).where(SetupProgress.user_id == user.id))
    }
    required = [s for s in STEPS if not s.optional]
    next_step = next((s for s in required if not done.get(s.key)), None)
    setup = HomeSetup(
        done=sum(1 for s in required if done.get(s.key)),
        required=len(required),
        next_key=next_step.key if next_step else None,
        next_title=next_step.title if next_step else None,
        has_roles=bool(pref.roles),
    )

    # Best open matches the user hasn't acted on, above their digest threshold.
    fresh = (
        select(Job, Company, Match)
        .join(Match, Match.job_id == Job.id)
        .join(Company, Company.id == Job.company_id)
        .where(
            Match.user_id == user.id,
            Match.status.in_(("new", "shown")),
            Match.filtered.is_(False),
            Match.checked,
            Match.score >= threshold,
            Job.closed_at.is_(None),
            ~select(Application.id)
            .where(Application.user_id == user.id, Application.job_id == Job.id)
            .exists(),
        )
    )
    good = db.scalar(select(func.count()).select_from(fresh.subquery())) or 0
    unread = (
        db.scalar(select(func.count()).select_from(fresh.where(Match.status == "new").subquery()))
        or 0
    )
    rows = db.execute(
        fresh.order_by(Match.score.desc(), Match.bonus.desc(), Job.first_seen.desc()).limit(
            TOP_MATCHES
        )
    ).all()
    ids = [j.id for j, _, _ in rows]
    srcs = _sources(db, ids, user)
    apps_by_job = _applications(db, user, ids)
    top = [
        JobOut(**_job_out(j, c, m, srcs.get(j.id, []), apps_by_job.get(j.id))) for j, c, m in rows
    ]

    # Applications: follow-ups due, upcoming interviews, counts.
    app_rows = db.execute(
        select(Application, Job, Company)
        .join(Job, Job.id == Application.job_id)
        .join(Company, Company.id == Job.company_id)
        .where(Application.user_id == user.id, states.on_tracker())
    ).all()
    active = 0
    follow_ups: list[HomeApp] = []
    interviews: list[HomeInterview] = []
    horizon = now + timedelta(days=INTERVIEW_DAYS)
    for app, job, company in app_rows:
        if app.state not in (*states.CLOSED, "ghosted"):
            active += 1
        if (
            app.state in states.WAITING
            and app.follow_up_at is not None
            and aware(app.follow_up_at) <= now
        ):
            follow_ups.append(
                HomeApp(
                    application_id=app.id,
                    title=job.title,
                    company=company.name,
                    state=app.state,
                    applied_at=app.applied_at,
                    follow_up_at=app.follow_up_at,
                )  # fmt: skip
            )
        if app.state in (*states.CLOSED, "ghosted"):
            continue
        for iv in app.interviews or []:
            at = _parse_at(iv.get("at", ""))
            if at and now - timedelta(hours=2) <= at <= horizon:
                interviews.append(
                    HomeInterview(
                        application_id=app.id,
                        title=job.title,
                        company=company.name,
                        at=at,
                        round=iv.get("title", ""),
                    )  # fmt: skip
                )
    interviews.sort(key=lambda i: i.at)
    follow_ups.sort(key=lambda a: aware(a.follow_up_at) if a.follow_up_at else now)

    review = (
        db.scalar(
            select(func.count()).where(
                ApplicationEvent.user_id == user.id,
                ApplicationEvent.needs_review.is_(True),
                ApplicationEvent.resolution == "",
            )
        )
        or 0
    )

    # Digest and job inbox health.
    state = db.get(MatchState, user.id)
    enabled = bool(pref.notify_email or pref.notify_telegram)
    next_at = None
    if enabled:
        local = now.astimezone(digest.tz_for(user, settings))
        last = digest.slot(pref, local)
        due_now = digest.due(user, pref, state, settings) is not None
        next_at = last if due_now else last + timedelta(days=1)
    channels = []
    if pref.notify_email and notify.email_ready(db, user.id):
        channels.append("email")
    if pref.notify_telegram and notify.telegram_ready(db, user.id):
        channels.append("telegram")
    cred = db.scalar(
        select(Credential).where(Credential.user_id == user.id, Credential.kind == "imap")
    )
    cursor = db.get(MailCursor, user.id)

    return HomeOut(
        setup=setup,
        counts=HomeCounts(
            good_matches=good,
            unread_matches=unread,
            follow_ups_due=len(follow_ups),
            review=review,
            active_applications=active,
            upcoming_interviews=len(interviews),
        ),
        top_matches=top,
        follow_ups=follow_ups[:5],
        interviews=interviews[:5],
        digest=HomeDigest(
            enabled=enabled,
            channels=channels,
            next_at=next_at,
            sent_at=state.digest_sent_at if state else None,
            ok=state.digest_ok if state else None,
            message=state.digest_message if state else "",
        ),
        inbox=HomeInbox(
            configured=bool(
                cred and cred.secret_encrypted and (cred.settings or {}).get("username")
            ),
            last_run_at=cursor.last_run_at if cursor else None,
            last_ok=cursor.last_ok if cursor else None,
            message=cursor.last_message if cursor else "",
        ),
        ai_available=llm.config_for(db, user, settings) is not None,
        threshold=threshold,
    )
