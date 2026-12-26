"""Matching status and the daily digest: its preview and a test send (Milestone 4)."""

from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import llm, notify
from app.config import Settings, get_settings
from app.db import get_db
from app.discovery.store import now_utc
from app.matching import digest
from app.models import Job, Match, MatchState, Preference, User
from app.schemas import DigestPreview, DigestTestResult, MatchingStatus
from app.security import current_user

router = APIRouter(prefix="/api/matching", tags=["matching"])


def _pref(db: Session, user: User) -> Preference:
    pref = db.get(Preference, user.id)
    if pref is None:
        pref = Preference(user_id=user.id)
        db.add(pref)
        db.commit()
    return pref


@router.get("/status", response_model=MatchingStatus)
def status(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    pref = _pref(db, user)
    state = db.get(MatchState, user.id)
    open_matches = (
        select(Match, Job)
        .join(Job, Job.id == Match.job_id)
        .where(Match.user_id == user.id, Match.status != "dismissed", Job.closed_at.is_(None))
    )

    def count(*where) -> int:
        return db.scalar(select(func.count()).select_from(open_matches.where(*where).subquery()))

    next_at, due_now = None, False
    if pref.notify_email or pref.notify_telegram:
        local = now_utc().astimezone(digest.tz_for(user, settings))
        last = digest.slot(pref, local)
        due_now = digest.due(user, pref, state, settings) is not None
        next_at = last if due_now else last + timedelta(days=1)
    return MatchingStatus(
        scored=count(Match.score.is_not(None)),
        unscored=count(Match.score.is_(None)),
        ai_read=count(Match.score_source == "ai"),
        above_threshold=count(
            Match.checked,
            Match.score >= pref.score_threshold,
            Match.filtered.is_(False),
            Match.digested_at.is_(None),
            Match.status.in_(("new", "shown")),
        ),
        ai_available=llm.config_for(db, user, settings) is not None,
        email_ready=notify.email_ready(db, user.id),
        telegram_ready=notify.telegram_ready(db, user.id),
        last_scored_at=state.last_scored_at if state else None,
        digest_sent_at=state.digest_sent_at if state else None,
        digest_ok=state.digest_ok if state else None,
        digest_message=state.digest_message if state else "",
        next_digest_at=next_at,
        digest_due=due_now,
    )


@router.get("/digest/preview", response_model=DigestPreview)
def preview(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """What the next digest would hold right now."""
    d = digest.build(db, user, _pref(db, user), settings)
    jobs = len(d.match_ids) + len(d.unchecked_ids)
    return DigestPreview(subject=d.subject, text=d.text, jobs=jobs, more=d.more)


@router.post("/digest/test", response_model=DigestTestResult)
def send_test(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Send the next digest now, as a test: its jobs still go out in the scheduled one."""
    pref = _pref(db, user)
    if not (pref.notify_email or pref.notify_telegram):
        return DigestTestResult(ok=False, message="Turn on email or Telegram first, and save.")
    d = digest.build(db, user, pref, settings)
    d.subject = "[Test] " + d.subject
    sent = digest.deliver(db, user, pref, d, settings)
    return DigestTestResult(ok=all(s.ok for s in sent), message=digest.summary(sent))
