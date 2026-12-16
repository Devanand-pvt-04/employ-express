"""Profile: resume import, fact bank, master resume PDF and Claude prompt pack (FB-1 to FB-4).

Stateless for Cloud Run: uploads are read in memory, previews go back to the browser, and
nothing is saved until the user approves it.
"""

import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import llm
from app.config import Settings, get_settings
from app.db import get_db
from app.models import Fact, ResumeContact, User, utcnow
from app.prompt_pack import build_pack, read_reply
from app.resume_parse import parse_resume
from app.resume_pdf import render_pdf, resume_data
from app.resume_text import UnreadableFile, extract_text
from app.schemas import (
    PARENT_KINDS,
    ApplyChangesIn,
    ApplyResult,
    ContactIn,
    ContactOut,
    FactDraft,
    FactIn,
    FactOut,
    FactSource,
    FactUpdate,
    ImportApply,
    ImportPreview,
    ProfileOut,
    PromptPackIn,
    PromptPackOut,
    PromptReplyIn,
    PromptReplyPreview,
)
from app.security import current_user

router = APIRouter(prefix="/api/profile", tags=["profile"])

MAX_FACTS = 500


def _facts(db: Session, user: User) -> list[Fact]:
    return list(
        db.scalars(select(Fact).where(Fact.user_id == user.id).order_by(Fact.sort_order, Fact.id))
    )


def _fact(db: Session, user: User, fact_id: int) -> Fact:
    fact = db.get(Fact, fact_id)
    if fact is None or fact.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such fact")
    return fact


def _contact(db: Session, user: User) -> ResumeContact:
    contact = db.get(ResumeContact, user.id)
    if contact is None:
        contact = ResumeContact(
            user_id=user.id, full_name=user.display_name or "", email=user.email
        )
        db.add(contact)
        db.flush()
    return contact


def _next_order(db: Session, user: User) -> int:
    orders = [f.sort_order for f in _facts(db, user)]
    return (max(orders) + 1) if orders else 0


def _check_room(db: Session, user: User, adding: int) -> None:
    if len(_facts(db, user)) + adding > MAX_FACTS:
        raise HTTPException(422, f"A fact bank holds up to {MAX_FACTS} facts.")


def _check_parent(db: Session, user: User, kind: str, parent_id: int | None) -> None:
    if parent_id is None:
        return
    parent = _fact(db, user, parent_id)
    if parent.kind not in PARENT_KINDS:
        raise HTTPException(422, "Only roles and projects can hold achievements.")
    if kind != "achievement":
        raise HTTPException(422, "Only achievements can sit under a role or project.")


def _add_draft(
    db: Session,
    user: User,
    draft: FactDraft | FactIn,
    source: str,
    order: int,
    parent_id: int | None = None,
) -> int:
    """Save a draft (and its children). Returns the next free sort order."""
    fields = draft.model_dump(exclude={"children", "parent_id"})
    fact = Fact(
        user_id=user.id,
        parent_id=parent_id,
        source=source,
        sort_order=order,
        verified_at=utcnow(),
        **fields,
    )
    db.add(fact)
    db.flush()
    order += 1
    if fact.kind in PARENT_KINDS:
        for child in getattr(draft, "children", []):
            child.kind = "achievement"
            order = _add_draft(db, user, child, source, order, fact.id)
    return order


def _count(drafts: list[FactDraft]) -> int:
    return sum(1 + len(d.children) for d in drafts)


# --- fact bank (FB-2) -------------------------------------------------------------


@router.get("", response_model=ProfileOut)
def get_profile(user: User = Depends(current_user), db: Session = Depends(get_db)):
    contact = _contact(db, user)
    db.commit()
    return ProfileOut(contact=ContactOut.model_validate(contact), facts=_facts(db, user))


@router.put("/contact", response_model=ContactOut)
def put_contact(body: ContactIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    contact = _contact(db, user)
    for key, value in body.model_dump().items():
        setattr(contact, key, value)
    db.commit()
    return contact


@router.post("/facts", response_model=FactOut, status_code=201)
def add_fact(body: FactIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _check_parent(db, user, body.kind, body.parent_id)
    _check_room(db, user, 1)
    _add_draft(db, user, body, "user", _next_order(db, user), body.parent_id)
    db.commit()
    return db.scalars(
        select(Fact).where(Fact.user_id == user.id).order_by(Fact.id.desc()).limit(1)
    ).one()


@router.patch("/facts/{fact_id}", response_model=FactOut)
def update_fact(
    fact_id: int,
    body: FactUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    fact = _fact(db, user, fact_id)
    current = FactOut.model_validate(fact).model_dump(include=set(FactIn.model_fields))
    changes = body.model_dump(exclude_unset=True)
    sort_order = changes.pop("sort_order", None)
    try:
        merged = FactIn(**{**current, **changes, "kind": fact.kind, "parent_id": None})
    except ValueError as exc:
        raise HTTPException(422, str(exc).splitlines()[-1].removeprefix("  Value error, ")) from exc
    for key in changes:
        setattr(fact, key, getattr(merged, key))
    fact.end, fact.current, fact.start = merged.end, merged.current, merged.start
    if sort_order is not None:
        fact.sort_order = sort_order
    fact.verified_at = utcnow()
    db.commit()
    return fact


@router.post("/facts/{fact_id}/verify", response_model=FactOut)
def verify_fact(fact_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Confirm a fact is still true without changing it."""
    fact = _fact(db, user, fact_id)
    fact.verified_at = utcnow()
    db.commit()
    return fact


@router.delete("/facts/{fact_id}", status_code=204)
def delete_fact(fact_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    fact = _fact(db, user, fact_id)
    db.execute(delete(Fact).where(Fact.parent_id == fact.id))  # its achievements go too
    db.delete(fact)
    db.commit()
    return Response(status_code=204)


# --- resume import (FB-1) ----------------------------------------------------------


@router.post("/import", response_model=ImportPreview)
async def import_preview(
    file: UploadFile = File(...),
    source: FactSource = Form("resume"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Read a resume (or LinkedIn profile PDF) and return draft facts. Saves nothing."""
    if source not in ("resume", "linkedin"):
        raise HTTPException(422, "Source must be resume or linkedin.")
    data = await file.read(5 * 1024 * 1024 + 1)
    try:
        text = await run_in_threadpool(extract_text, file.filename or "", data)
    except UnreadableFile as exc:
        raise HTTPException(422, str(exc)) from exc
    conf = llm.config_for(db, user, settings)
    contact, facts, warnings, used_ai = await run_in_threadpool(
        parse_resume, text, conf, settings.llm_timeout
    )
    return ImportPreview(
        source=source, contact=contact, facts=facts, used_ai=used_ai, warnings=warnings
    )


@router.post("/import/apply", response_model=ApplyResult)
def import_apply(
    body: ImportApply, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """Save the facts the user kept from an import preview."""
    if body.source not in ("resume", "linkedin"):
        raise HTTPException(422, "Source must be resume or linkedin.")
    deleted = 0
    if body.replace_imported:
        old = [f for f in _facts(db, user) if f.source in ("resume", "linkedin")]
        deleted = len(old)
        for f in old:
            db.delete(f)
        db.flush()
    _check_room(db, user, _count(body.facts))
    order = _next_order(db, user)
    for draft in body.facts:
        order = _add_draft(db, user, draft, body.source, order)
    if body.contact is not None:
        contact = _contact(db, user)
        for key, value in body.contact.model_dump().items():
            if value:  # blank fields keep what's saved
                setattr(contact, key, value)
    db.commit()
    return ApplyResult(added=_count(body.facts), deleted=deleted)


# --- master resume (FB-3) -----------------------------------------------------------


def _filename(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_") or "Resume"
    return f"{slug}_Resume.pdf"


@router.get("/resume.pdf")
async def master_resume(user: User = Depends(current_user), db: Session = Depends(get_db)):
    facts = _facts(db, user)
    if not any(f.in_resume for f in facts):
        raise HTTPException(422, "Add some facts first: import a resume or add them by hand.")
    contact = db.get(ResumeContact, user.id)
    data = resume_data(contact, facts, user.display_name or user.email)
    pdf = await run_in_threadpool(render_pdf, data)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{_filename(data["name"])}"'},
    )


# --- Claude prompt pack (FB-4) --------------------------------------------------------


@router.post("/prompt-pack", response_model=PromptPackOut)
def prompt_pack(
    body: PromptPackIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    facts = _facts(db, user)
    if not facts:
        raise HTTPException(422, "Add some facts first: import a resume or add them by hand.")
    text = build_pack(db.get(ResumeContact, user.id), facts, body.jds, body.goal)
    return PromptPackOut(text=text, fact_count=len(facts))


@router.post("/prompt-pack/preview", response_model=PromptReplyPreview)
def prompt_reply_preview(
    body: PromptReplyIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """Read Claude's reply into proposed changes. Saves nothing."""
    changes, errors = read_reply(body.reply, db.get(ResumeContact, user.id), _facts(db, user))
    return PromptReplyPreview(changes=changes, errors=errors)


@router.post("/prompt-pack/apply", response_model=ApplyResult)
def prompt_reply_apply(
    body: ApplyChangesIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """Apply the proposed changes the user approved."""
    result = ApplyResult()
    adds = [c for c in body.changes if c.op == "add"]
    _check_room(db, user, len(adds))
    order = _next_order(db, user)
    for change in body.changes:
        if change.op == "delete":
            fact = _fact(db, user, change.fact_id or 0)
            db.execute(delete(Fact).where(Fact.parent_id == fact.id))
            db.delete(fact)
            result.deleted += 1
        elif change.after is None:
            raise HTTPException(422, f"The {change.op} change has no fact.")
        elif change.op == "update":
            fact = _fact(db, user, change.fact_id or 0)
            for key, value in change.after.model_dump(exclude={"children", "kind"}).items():
                setattr(fact, key, value)
            fact.verified_at = utcnow()
            result.updated += 1
        else:
            _check_parent(db, user, change.after.kind, change.parent_id)
            change.after.children = []
            order = _add_draft(db, user, change.after, "claude", order, change.parent_id)
            result.added += 1
    db.commit()
    return result
