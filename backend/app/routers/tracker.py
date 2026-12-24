"""Application tracking (Milestone 6): the tracker board, each application's timeline, and the
review queue for emails the app wasn't sure about (APP-1, TRK-1 to TRK-5)."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.discovery.store import aware, now_utc
from app.models import (
    Application,
    ApplicationEvent,
    Company,
    Document,
    Job,
    Match,
    Preference,
    User,
)
from app.schemas import (
    AppChoice,
    AppDocument,
    ApplicationDetail,
    ApplicationIn,
    ApplicationOut,
    ApplicationPatch,
    EventOut,
    ReviewAction,
    ReviewItem,
    SavedJobOut,
    TrackerBoard,
    TrackerSummary,
)
from app.security import current_user
from app.tracking import states
from app.tracking.classify import Email, Target, link

router = APIRouter(prefix="/api/tracker", tags=["tracker"])


def _pending_review(db: Session, user_id: int):
    return select(ApplicationEvent).where(
        ApplicationEvent.user_id == user_id,
        ApplicationEvent.needs_review.is_(True),
        ApplicationEvent.resolution == "",
    )


def _due(app: Application, now: datetime) -> bool:
    if app.state not in states.WAITING or app.follow_up_at is None:
        return False
    return aware(app.follow_up_at) <= now


def _doc_out(doc: Document | None) -> AppDocument | None:
    if doc is None:
        return None
    return AppDocument(id=doc.id, title=doc.title, created_at=doc.created_at, sent_at=doc.sent_at)


def _out(
    db: Session,
    app: Application,
    job: Job,
    company: Company,
    review: int = 0,
    docs: dict[int, Document] | None = None,
) -> ApplicationOut:
    if docs is not None:
        doc = docs.get(app.document_id) if app.document_id else None
    else:
        doc = db.get(Document, app.document_id) if app.document_id else None
    return ApplicationOut(
        id=app.id, job_id=job.id, title=job.title, company=company.name,
        location=job.location, url=job.url, job_closed=job.closed_at is not None,
        state=app.state, applied_at=app.applied_at, last_event_at=app.last_event_at,
        follow_up_at=app.follow_up_at, follow_up_due=_due(app, now_utc()), notes=app.notes,
        contacts=list(app.contacts or []), interviews=list(app.interviews or []),
        document=_doc_out(doc), review=review, created_at=app.created_at,
    )  # fmt: skip


def _owned(db: Session, user: User, app_id: int) -> tuple[Application, Job, Company]:
    row = db.execute(
        select(Application, Job, Company)
        .join(Job, Job.id == Application.job_id)
        .join(Company, Company.id == Job.company_id)
        .where(Application.id == app_id, Application.user_id == user.id)
    ).first()
    if row is None:
        raise HTTPException(404, "No such application")
    return row[0], row[1], row[2]


def _match(db: Session, user: User, job_id: int) -> Match | None:
    return db.scalar(select(Match).where(Match.user_id == user.id, Match.job_id == job_id))


def _restore(match: Match | None) -> None:
    """Working on a dismissed job again un-dismisses it, or the tracker would hide it."""
    if match is not None and match.status == "dismissed":
        match.status = "shown"


def _pref(db: Session, user: User) -> Preference | None:
    return db.get(Preference, user.id)


def _document(db: Session, user: User, doc_id: int, job_id: int) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None or doc.user_id != user.id or doc.kind != "tailored_resume":
        raise HTTPException(404, "No such resume version")
    if doc.job_id not in (job_id, None):
        raise HTTPException(422, "That resume version was made for another job.")
    return doc


def _review_counts(db: Session, user: User) -> dict[int, int]:
    rows = db.execute(
        select(ApplicationEvent.application_id, func.count())
        .where(
            ApplicationEvent.user_id == user.id,
            ApplicationEvent.needs_review.is_(True),
            ApplicationEvent.resolution == "",
            ApplicationEvent.application_id.is_not(None),
        )
        .group_by(ApplicationEvent.application_id)
    ).all()
    return {a: n for a, n in rows}


@router.get("/board", response_model=TrackerBoard)
def board(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Application, Job, Company)
        .join(Job, Job.id == Application.job_id)
        .join(Company, Company.id == Job.company_id)
        .where(Application.user_id == user.id, states.on_tracker())
        .order_by(Application.last_event_at.desc(), Application.id.desc())
    ).all()
    counts = _review_counts(db, user)
    # One query for every resume version on the board, not one per card.
    doc_ids = {a.document_id for a, _, _ in rows if a.document_id}
    docs = (
        {d.id: d for d in db.scalars(select(Document).where(Document.id.in_(doc_ids)))}
        if doc_ids
        else {}
    )
    tracked = {a.job_id for a, _, _ in rows}
    saved = db.execute(
        select(Match, Job, Company)
        .join(Job, Job.id == Match.job_id)
        .join(Company, Company.id == Job.company_id)
        .where(Match.user_id == user.id, Match.status == "saved", Job.closed_at.is_(None))
        .order_by(Match.updated_at.desc())
    ).all()
    review = db.scalar(select(func.count()).select_from(_pending_review(db, user.id).subquery()))
    return TrackerBoard(
        applications=[_out(db, a, j, c, counts.get(a.id, 0), docs) for a, j, c in rows],
        saved_jobs=[
            SavedJobOut(
                job_id=j.id,
                title=j.title,
                company=c.name,
                location=j.location,
                url=j.url,
                score=m.score,
            )  # fmt: skip
            for m, j, c in saved
            if j.id not in tracked
        ],
        review=review or 0,
    )


@router.get("/summary", response_model=TrackerSummary)
def summary(user: User = Depends(current_user), db: Session = Depends(get_db)):
    now = now_utc()
    apps = db.scalars(
        select(Application).where(
            Application.user_id == user.id,
            Application.state.in_(states.WAITING),
            Application.follow_up_at.is_not(None),
        )
    ).all()
    review = db.scalar(select(func.count()).select_from(_pending_review(db, user.id).subquery()))
    return TrackerSummary(review=review or 0, follow_ups_due=sum(_due(a, now) for a in apps))


@router.post("/applications", response_model=ApplicationOut)
def track(body: ApplicationIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Start tracking a job, or move it on: "Apply" marks it Applying and opens the posting;
    the user confirms Applied after submitting (APP-1)."""
    row = db.execute(
        select(Job, Company, Match)
        .join(Company, Company.id == Job.company_id)
        .join(Match, Match.job_id == Job.id)
        .where(Job.id == body.job_id, Match.user_id == user.id)
    ).first()
    if row is None:
        raise HTTPException(404, "No such job")
    job, company, match = row
    _restore(match)
    app = db.scalar(
        select(Application).where(Application.user_id == user.id, Application.job_id == job.id)
    )
    now = now_utc()
    if app is None:
        app = Application(
            user_id=user.id, job_id=job.id, state="saved", last_event_at=now, notes="",
            contacts=[], interviews=[], created_at=now,
        )  # fmt: skip
        db.add(app)
        db.flush()
    if body.document_id is not None:
        app.document_id = _document(db, user, body.document_id, job.id).id
    if body.state != app.state and states.RANK.get(body.state, 0) >= states.RANK.get(app.state, 0):
        states.move(db, app, body.state, pref=_pref(db, user), at=now)
    elif body.state == "applied" and app.document_id:
        states.mark_document_sent(db, app.document_id, now)
    db.commit()
    return _out(db, app, job, company)


def _events(db: Session, app: Application) -> list[EventOut]:
    rows = db.scalars(
        select(ApplicationEvent)
        .where(ApplicationEvent.application_id == app.id)
        .order_by(ApplicationEvent.created_at.desc(), ApplicationEvent.id.desc())
    ).all()
    out = [EventOut.model_validate(e) for e in rows]
    # The latest status change can be undone when the app made it.
    for e in out:
        if e.kind == "status_change":
            e.can_undo = e.source != "user" and e.to_state == app.state
            break
    return out


@router.get("/applications/{app_id}", response_model=ApplicationDetail)
def get_application(app_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    app, job, company = _owned(db, user, app_id)
    docs = db.scalars(
        select(Document)
        .where(
            Document.user_id == user.id,
            Document.kind == "tailored_resume",
            Document.job_id == job.id,
        )
        .order_by(Document.created_at.desc())
    ).all()
    base = _out(db, app, job, company, _review_counts(db, user).get(app.id, 0))
    return ApplicationDetail(
        **base.model_dump(),
        events=_events(db, app),
        documents=[d for d in (_doc_out(x) for x in docs) if d],
    )


@router.patch("/applications/{app_id}", response_model=ApplicationOut)
def update_application(
    app_id: int,
    body: ApplicationPatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    app, job, company = _owned(db, user, app_id)
    sent = body.model_fields_set
    if "document_id" in sent:
        app.document_id = (
            _document(db, user, body.document_id, job.id).id if body.document_id else None
        )
    if body.notes is not None:
        app.notes = body.notes
    if body.contacts is not None:
        app.contacts = [c.model_dump() for c in body.contacts]
    if body.interviews is not None:
        app.interviews = [
            {**i.model_dump(mode="json")}
            for i in sorted(body.interviews, key=lambda i: aware(i.at))
        ]
    if "follow_up_at" in sent:
        app.follow_up_at = body.follow_up_at
        app.reminded_at = None
    if body.state is not None and body.state != app.state:
        if body.state in states.NOT_APPLIED:
            _restore(_match(db, user, job.id))
        states.move(db, app, body.state, pref=_pref(db, user))
    elif body.state == "applied" and app.document_id:
        states.mark_document_sent(db, app.document_id)
    db.commit()
    counts = _review_counts(db, user)
    return _out(db, app, job, company, counts.get(app.id, 0))


@router.delete("/applications/{app_id}", status_code=204)
def stop_tracking(app_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    app, job, _ = _owned(db, user, app_id)
    match = _match(db, user, job.id)
    if match is not None and match.status == "saved":
        match.status = "shown"  # or it would come straight back as a saved job
    db.delete(app)
    db.commit()
    return Response(status_code=204)


@router.post("/events/{event_id}/undo", response_model=ApplicationOut)
def undo(event_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Put back a status the app changed on its own (from an email, or ghosting)."""
    event = db.get(ApplicationEvent, event_id)
    if event is None or event.user_id != user.id or event.application_id is None:
        raise HTTPException(404, "No such event")
    app, job, company = _owned(db, user, event.application_id)
    latest = next((e for e in _events(db, app) if e.kind == "status_change"), None)
    if latest is None or latest.id != event.id or not latest.can_undo:
        raise HTTPException(422, "Only the app's latest status change can be undone.")
    states.move(db, app, event.from_state, pref=_pref(db, user))
    db.commit()
    return _out(db, app, job, company)


# --- review queue (TRK-3) ----------------------------------------------------------------------


def _choices(db: Session, user: User) -> tuple[list[Target], dict[int, AppChoice]]:
    rows = db.execute(
        select(Application, Job, Company)
        .join(Job, Job.id == Application.job_id)
        .join(Company, Company.id == Job.company_id)
        .where(Application.user_id == user.id)
        .order_by(Application.last_event_at.desc())
    ).all()
    targets = [Target(a.id, c.name, j.title, a.state) for a, j, c in rows]
    labels = {
        a.id: AppChoice(id=a.id, label=f"{j.title} at {c.name}", state=a.state) for a, j, c in rows
    }
    return targets, labels


@router.get("/review", response_model=list[ReviewItem])
def review_queue(user: User = Depends(current_user), db: Session = Depends(get_db)):
    events = db.scalars(
        _pending_review(db, user.id).order_by(ApplicationEvent.created_at.desc())
    ).all()
    targets, labels = _choices(db, user)
    out = []
    for e in events:
        name, _, addr = e.email_from.rpartition("<")
        mail = Email(
            msg_id="", sender=addr.rstrip(">").strip() or e.email_from,
            sender_name=name.strip(), subject=e.email_subject, text=e.email_snippet,
        )  # fmt: skip
        _, _, cands = link(mail, targets)
        if e.application_id and e.application_id not in cands:
            cands = [e.application_id] + cands
        out.append(
            ReviewItem(
                **EventOut.model_validate(e).model_dump(),
                application=labels.get(e.application_id) if e.application_id else None,
                candidates=[labels[c] for c in cands if c in labels],
            )
        )
    return out


@router.post("/review/{event_id}", response_model=EventOut)
def resolve(
    event_id: int,
    body: ReviewAction,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Accept an email's suggestion (optionally for another application or another status),
    or ignore it."""
    event = db.get(ApplicationEvent, event_id)
    if event is None or event.user_id != user.id or not event.needs_review:
        raise HTTPException(404, "No such email to review")
    if body.action == "ignore":
        event.resolution = "ignored"
        event.needs_review = False
        db.commit()
        return EventOut.model_validate(event)
    app_id = body.application_id or event.application_id
    if app_id is None:
        raise HTTPException(422, "Pick the application this email is about.")
    app, _, _ = _owned(db, user, app_id)
    event.application_id = app.id
    event.needs_review = False
    event.resolution = "accepted"
    app.last_event_at = now_utc()
    target = body.state if body.state is not None else event.suggested_state
    if target and target != app.state:
        states.move(db, app, target, pref=_pref(db, user))
    elif app.state in states.WAITING:
        app.follow_up_at = None  # they wrote back
    db.commit()
    return EventOut.model_validate(event)
