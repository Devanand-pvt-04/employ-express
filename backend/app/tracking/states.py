"""The application pipeline (TRK-1) and the rules for moving along it."""

from datetime import datetime, timedelta

from sqlalchemy import and_, exists, not_
from sqlalchemy.orm import Session

from app.discovery.store import now_utc
from app.models import Application, ApplicationEvent, Document, Job, Match, Preference

LABELS = {
    "saved": "Saved",
    "applying": "Applying",
    "applied": "Applied",
    "screening": "Screening",
    "interview": "Interview",
    "offer": "Offer",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
    "ghosted": "Ghosted",
}
# How far along each open state is. Ghosted counts as Applied: any reply brings it back.
RANK = {
    "saved": 0, "applying": 1, "applied": 2, "ghosted": 2, "screening": 3, "interview": 4,
    "offer": 5,
}  # fmt: skip
CLOSED = ("rejected", "withdrawn")
# Not submitted yet: dismissing the job takes these off the tracker.
NOT_APPLIED = ("saved", "applying")
# States still waiting on the company: ghosting and follow-ups apply to these.
WAITING = ("applied", "screening", "interview")
# What each kind of email means for the status (TRK-2).
STATE_FOR_EMAIL = {
    "received": "applied",
    "assessment": "screening",
    "interview": "interview",
    "offer": "offer",
    "rejection": "rejected",
}


def on_tracker():
    """SQL condition for the applications the tracker shows: all but those not submitted yet whose
    job was dismissed. They're hidden, not deleted, so restoring the job brings back their notes
    and timeline, and a later "we received your application" email still finds them."""
    dismissed = exists().where(
        Match.user_id == Application.user_id,
        Match.job_id == Application.job_id,
        Match.status == "dismissed",
    )
    return not_(and_(Application.state.in_(NOT_APPLIED), dismissed))


def applied_to(user_id: int):
    """SQL condition for the jobs this user has applied to (or got further with). They live on the
    tracker only, so the Jobs page leaves them out."""
    return exists().where(
        Application.user_id == user_id,
        Application.job_id == Job.id,
        Application.state.not_in(NOT_APPLIED),
    )


def advances(current: str, new: str) -> bool:
    """Whether an email may move an application from `current` to `new` on its own: only
    forward, never out of Rejected or Withdrawn, and never from an Offer to Rejected. The user
    can move it anywhere by hand."""
    if current == new or current in CLOSED:
        return False
    if new == "rejected":
        return current != "offer"
    return RANK.get(new, -1) > RANK.get(current, 99)


def follow_up_default(pref: Preference | None, applied_at: datetime) -> datetime | None:
    days = pref.follow_up_after_days if pref else 7
    return applied_at + timedelta(days=days) if days and days > 0 else None


def move(
    db: Session,
    app: Application,
    new: str,
    source: str = "user",
    pref: Preference | None = None,
    at: datetime | None = None,
) -> ApplicationEvent | None:
    """Change an application's status and record it. Returns the event, None if unchanged."""
    if new == app.state:
        return None
    at = at or now_utc()
    event = ApplicationEvent(
        user_id=app.user_id,
        application_id=app.id,
        kind="status_change",
        from_state=app.state,
        to_state=new,
        source=source,
        created_at=at,
    )
    db.add(event)
    app.state = new
    app.last_event_at = at
    if new == "applied" and app.applied_at is None:
        app.applied_at = at
        app.follow_up_at = follow_up_default(pref, at)
    if RANK.get(new, 0) > RANK["applied"] or new in CLOSED:
        app.follow_up_at = None  # heard back, or done: nothing to follow up
    if new in ("applied", "screening", "interview", "offer") and app.document_id:
        mark_document_sent(db, app.document_id, at)
    return event


def mark_document_sent(db: Session, document_id: int, at: datetime | None = None) -> None:
    """The resume version linked to an application went out with it (TAIL-5): keep it."""
    doc = db.get(Document, document_id)
    if doc is not None and doc.sent_at is None:
        doc.sent_at = at or now_utc()
