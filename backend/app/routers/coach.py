"""The LinkedIn profile coach (COACH-1 to COACH-6).

The uploaded file is read in memory and only what was read from it is kept, with the audit,
so edits can be marked as applied (COACH-4).
"""

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import coach, linkedin, llm, tailor
from app.config import Settings, get_settings
from app.db import get_db
from app.models import Document, Fact, Preference, ResumeContact, User, utcnow
from app.resume_text import MAX_BYTES, UnreadableFile
from app.schemas import (
    CoachAudit,
    CoachEditIn,
    CoachStatus,
    DocumentOut,
    LinkedInProfile,
)
from app.security import current_user

router = APIRouter(prefix="/api/coach", tags=["coach"])

KEEP = 12  # audits kept per user


def _ask(db: Session, user: User, settings: Settings):
    conf = llm.config_for(db, user, settings)
    if conf is None:
        return None, None

    def ask(system: str, prompt: str) -> dict:
        return llm.chat_json(conf, system, prompt, timeout=min(settings.llm_timeout, 55))

    return conf, ask


def _run(
    db: Session, user: User, profile: LinkedInProfile, notes: list[str], ask, carry: dict
) -> Document:
    """Audit a profile and save it. carry: edits applied in an earlier audit, by id and text."""
    facts = list(db.scalars(select(Fact).where(Fact.user_id == user.id)))
    if not facts:
        raise HTTPException(
            422, "Add your facts first (import your resume on Profile); the coach compares them."
        )
    bank = tailor.Bank(facts)
    pref = db.get(Preference, user.id)
    jd, basis, n_jobs = coach.jd_skills(db, user, pref)
    edits, issues = coach.audit(profile, bank, db.get(ResumeContact, user.id), pref, jd, ask)
    for e in edits:
        if (e.id, e.suggested) in carry:
            e.applied_at = carry[(e.id, e.suggested)]
    if n_jobs == 0:
        basis = "no saved jobs yet: save jobs on the Jobs screen to see what they ask for"
    doc = Document(
        user_id=user.id,
        kind=coach.KIND,
        title=profile.headline or profile.name or "LinkedIn profile",
        fact_ids=sorted({i for e in edits for i in e.fact_ids}),
        content={
            "v": 1,
            "profile": profile.model_dump(),
            "edits": [e.model_dump(mode="json") for e in edits],
            "issues": [i.model_dump(mode="json") for i in issues],
            "jd_skills": [s.model_dump() for s in coach.jd_table(jd, profile, bank)],
            "jd_basis": basis,
            "notes": notes,
        },
    )
    db.add(doc)
    db.flush()
    old = db.scalars(
        select(Document)
        .where(Document.user_id == user.id, Document.kind == coach.KIND)
        .order_by(Document.created_at.desc(), Document.id.desc())
        .offset(KEEP)
    ).all()
    for d in old:
        db.delete(d)
    db.commit()
    return doc


def _out(doc: Document) -> CoachAudit:
    c = doc.content
    return CoachAudit(
        id=doc.id,
        created_at=doc.created_at,
        profile=c.get("profile") or {},
        edits=c.get("edits") or [],
        issues=c.get("issues") or [],
        jd_skills=c.get("jd_skills") or [],
        jd_basis=c.get("jd_basis") or "",
        notes=c.get("notes") or [],
    )


def _audit(db: Session, user: User, audit_id: int) -> Document:
    doc = db.get(Document, audit_id)
    if doc is None or doc.user_id != user.id or doc.kind != coach.KIND:
        raise HTTPException(404, "No such audit")
    return doc


def _applied(doc: Document) -> dict:
    return {
        (e["id"], e.get("suggested", "")): e["applied_at"]
        for e in doc.content.get("edits") or []
        if e.get("applied_at")
    }


@router.post("/upload", response_model=CoachAudit, status_code=201)
async def upload(
    file: UploadFile = File(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Read the profile PDF or data export and audit it (COACH-1, COACH-2)."""
    data = await file.read(MAX_BYTES + 1)
    conf, ask = _ask(db, user, settings)
    try:
        profile, notes = await run_in_threadpool(
            linkedin.read_upload, file.filename or "", data, conf, settings.llm_timeout
        )
    except UnreadableFile as exc:
        raise HTTPException(422, str(exc)) from exc
    if not (profile.headline or profile.positions or profile.skills):
        raise HTTPException(
            422, "Nothing could be read from that file. Is it your LinkedIn profile?"
        )
    prev = coach.latest(db, user.id)
    carry = _applied(prev) if prev else {}
    doc = await run_in_threadpool(_run, db, user, profile, notes, ask, carry)
    return _out(doc)


@router.get("/audits", response_model=list[DocumentOut])
def audits(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(
        select(Document)
        .where(Document.user_id == user.id, Document.kind == coach.KIND)
        .order_by(Document.created_at.desc(), Document.id.desc())
    ).all()


@router.get("/audits/latest", response_model=CoachAudit | None)
def latest_audit(user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc = coach.latest(db, user.id)
    return _out(doc) if doc else None


@router.get("/audits/{audit_id}", response_model=CoachAudit)
def get_audit(audit_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _out(_audit(db, user, audit_id))


@router.post("/audits/{audit_id}/refresh", response_model=CoachAudit, status_code=201)
def refresh(
    audit_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Audit the same profile again, against the fact bank and saved jobs as they are now.
    Edits already applied stay marked."""
    doc = _audit(db, user, audit_id)
    profile = LinkedInProfile.model_validate(doc.content.get("profile") or {})
    _conf, ask = _ask(db, user, settings)
    return _out(_run(db, user, profile, doc.content.get("notes") or [], ask, _applied(doc)))


@router.patch("/audits/{audit_id}/edits/{edit_id}", response_model=CoachAudit)
def mark_edit(
    audit_id: int,
    edit_id: str,
    body: CoachEditIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Mark a suggested edit as applied on LinkedIn, or not (COACH-4)."""
    doc = _audit(db, user, audit_id)
    content = dict(doc.content)
    edits = [dict(e) for e in content.get("edits") or []]
    edit = next((e for e in edits if e["id"] == edit_id), None)
    if edit is None:
        raise HTTPException(404, "No such edit")
    edit["applied_at"] = utcnow().isoformat() if body.applied else None
    content["edits"] = edits
    doc.content = content  # a new dict, so the JSON column is saved
    db.commit()
    return _out(doc)


@router.delete("/audits/{audit_id}", status_code=204)
def delete_audit(audit_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(_audit(db, user, audit_id))
    db.commit()
    return Response(status_code=204)


@router.get("/status", response_model=CoachStatus)
def status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc = coach.latest(db, user.id)
    edits = (doc.content.get("edits") or []) if doc else []
    return CoachStatus(
        last_audit_at=doc.created_at if doc else None,
        applied=sum(1 for e in edits if e.get("applied_at")),
        edits=len(edits),
        reminder=coach.reminder(db, user, None),
    )
