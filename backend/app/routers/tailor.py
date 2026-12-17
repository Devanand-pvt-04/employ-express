"""Tailored resumes (TAIL-1 to TAIL-5).

Stateless: a preview goes back to the browser and is saved only when the user approves it.
The approved plan is checked again here before it's rendered or saved.
"""

import re

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import llm, tailor
from app.config import Settings, get_settings
from app.db import get_db
from app.models import Company, Document, Fact, Job, ResumeContact, User, utcnow
from app.resume_pdf import render_pdf, resume_data
from app.routers.discovery import _owned
from app.schemas import (
    DocumentOut,
    RenderedPlan,
    SentIn,
    TailoredDocument,
    TailorPlan,
    TailorPreview,
)
from app.security import current_user

router = APIRouter(prefix="/api/tailor", tags=["tailor"])

KIND = "tailored_resume"
MAX_VERSIONS = 300


def _bank(db: Session, user: User) -> tailor.Bank:
    facts = list(db.scalars(select(Fact).where(Fact.user_id == user.id)))
    if not any(f.in_resume for f in facts):
        raise HTTPException(422, "Add some facts first: import a resume on the Profile screen.")
    return tailor.Bank(facts)


def _name(user: User) -> str:
    return user.display_name or user.email


def _documents(db: Session, user: User, job_id: int | None = None) -> list[Document]:
    q = select(Document).where(Document.user_id == user.id, Document.kind == KIND)
    if job_id is not None:
        q = q.where(Document.job_id == job_id)
    return list(db.scalars(q.order_by(Document.created_at.desc(), Document.id.desc())))


def _document(db: Session, user: User, doc_id: int) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None or doc.user_id != user.id or doc.kind != KIND:
        raise HTTPException(404, "No such resume version")
    return doc


def _checked(bank: tailor.Bank, contact: ResumeContact | None, plan: TailorPlan) -> dict:
    try:
        return tailor.validate(bank, contact, plan.model_dump())
    except tailor.PlanError as exc:
        raise HTTPException(422, str(exc)) from exc


def _filename(name: str, company: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", f"{name} {company}").strip("_") or "Resume"
    return f"{slug}_Resume.pdf"


def _pdf(pdf: bytes, filename: str) -> Response:
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.post("/jobs/{job_id}/preview", response_model=TailorPreview)
async def preview(
    job_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Tailor the resume to a job (TAIL-1, TAIL-2, TAIL-4). Saves nothing."""
    job, company, _match = _owned(db, user, job_id)
    bank = _bank(db, user)
    contact = db.get(ResumeContact, user.id)
    conf = llm.config_for(db, user, settings)
    ask = None
    if conf is not None:

        def ask(system: str, prompt: str) -> dict:
            return llm.chat_json(conf, system, prompt, timeout=min(settings.llm_timeout, 55))

    plan, terms, changes, warnings, used_ai = await run_in_threadpool(
        tailor.tailor, bank, contact, job, company.name, ask
    )
    data = tailor.render(bank, contact, plan, _name(user))
    master = resume_data(contact, bank.facts, _name(user))
    return TailorPreview(
        job_id=job.id,
        title=job.title,
        company=company.name,
        used_ai=used_ai,
        plan=plan,
        master=master,
        tailored=data,
        changes=[c.__dict__ for c in changes],
        gap=tailor.gap_report(bank, terms, data),
        warnings=warnings,
        documents=_documents(db, user, job.id),
    )


@router.post("/jobs/{job_id}/render", response_model=RenderedPlan)
def render_plan(
    job_id: int,
    plan: TailorPlan,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """The resume data and gap report for an edited plan (bullets switched back, skills
    added), checked. Saves nothing."""
    job, _company, _match = _owned(db, user, job_id)
    bank = _bank(db, user)
    contact = db.get(ResumeContact, user.id)
    clean = _checked(bank, contact, plan)
    data = tailor.render(bank, contact, clean, _name(user))
    gap = tailor.gap_report(bank, tailor.job_terms(job, bank.skills), data)
    return RenderedPlan(plan=clean, data=data, gap=gap)


@router.post("/jobs/{job_id}/resume.pdf")
async def preview_pdf(
    job_id: int,
    plan: TailorPlan,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """The PDF of a plan before it's saved."""
    _job, company, _match = _owned(db, user, job_id)
    bank = _bank(db, user)
    contact = db.get(ResumeContact, user.id)
    data = tailor.render(bank, contact, _checked(bank, contact, plan), _name(user))
    return _pdf(await run_in_threadpool(render_pdf, data), _filename(data["name"], company.name))


@router.post("/jobs/{job_id}/documents", response_model=TailoredDocument, status_code=201)
def save(
    job_id: int,
    plan: TailorPlan,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Save the version the user approved (TAIL-3)."""
    job, company, _match = _owned(db, user, job_id)
    bank = _bank(db, user)
    contact = db.get(ResumeContact, user.id)
    clean = _checked(bank, contact, plan)
    data = tailor.render(bank, contact, clean, _name(user))
    gap = tailor.gap_report(bank, tailor.job_terms(job, bank.skills), data)
    latest = next(iter(_documents(db, user, job.id)), None)
    if latest is not None and latest.content.get("data") == data:
        return _out(latest)  # the same as the last saved version
    if len(_documents(db, user)) >= MAX_VERSIONS:
        raise HTTPException(422, "You have a lot of saved versions. Delete some unsent ones first.")
    doc = Document(
        user_id=user.id,
        kind=KIND,
        job_id=job.id,
        title=f"{job.title} at {company.name}",
        fact_ids=tailor.used_fact_ids(clean),
        content={"v": tailor.VERSION, "plan": clean, "data": data, "gap": gap},
    )
    db.add(doc)
    db.commit()
    return _out(doc)


def _out(doc: Document) -> TailoredDocument:
    return TailoredDocument(
        **DocumentOut.model_validate(doc).model_dump(),
        plan=doc.content.get("plan") or {},
        data=doc.content.get("data") or {},
        gap=doc.content.get("gap"),
    )


@router.get("/documents", response_model=list[DocumentOut])
def list_documents(
    job_id: int | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    return _documents(db, user, job_id)


@router.get("/documents/{doc_id}", response_model=TailoredDocument)
def get_document(doc_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _out(_document(db, user, doc_id))


@router.get("/documents/{doc_id}/resume.pdf")
async def document_pdf(
    doc_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """The saved version's PDF, rendered from the exact text that was approved (TAIL-5)."""
    doc = _document(db, user, doc_id)
    data = doc.content["data"]
    company = ""
    if doc.job_id and (job := db.get(Job, doc.job_id)):
        company = (db.get(Company, job.company_id) or Company(name="")).name
    return _pdf(await run_in_threadpool(render_pdf, data), _filename(data["name"], company))


@router.post("/documents/{doc_id}/sent", response_model=DocumentOut)
def mark_sent(
    doc_id: int, body: SentIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """Record that this version went out with an application (TAIL-5)."""
    doc = _document(db, user, doc_id)
    doc.sent_at = utcnow() if body.sent else None
    db.commit()
    return doc


@router.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc = _document(db, user, doc_id)
    if doc.sent_at is not None:
        raise HTTPException(422, "This version was sent with an application, so it's kept.")
    db.delete(doc)
    db.commit()
    return Response(status_code=204)
