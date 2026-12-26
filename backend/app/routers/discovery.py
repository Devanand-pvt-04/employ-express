"""Discovery: the company watch list, suggestions, the jobs list and adding a job by hand
(DISC-1 to DISC-7)."""

import time
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.orm import Session

from app import llm
from app.config import Settings, get_settings
from app.db import get_db
from app.discovery import alerts, ats, capture, explore, jd
from app.discovery import run as discovery
from app.discovery.http import Robots, make_client
from app.discovery.store import (
    Seen,
    aware,
    ensure_match,
    find_company,
    get_company,
    now_utc,
    upsert_job,
)
from app.discovery.text import clip, content_hash, normalize_title
from app.matching import parse
from app.matching import run as matching
from app.models import (
    Application,
    Company,
    Credential,
    Job,
    JobSource,
    MailCursor,
    Match,
    Preference,
    SourceState,
    SuggestionDismissal,
    User,
    Watch,
)
from app.schemas import (
    AdapterHealth,
    BulkStatusIn,
    BulkStatusOut,
    CapturedJob,
    CompanyOut,
    DiscoveryStatus,
    ExploreHealth,
    InboxStatus,
    JobDetail,
    JobOut,
    JobPage,
    JobPageIn,
    JobSourceOut,
    JobStatusIn,
    ManualJobIn,
    RunResult,
    SourceHealth,
    SuggestionOut,
    WatchIn,
    WatchResult,
)
from app.security import current_user
from app.tracking import states

router = APIRouter(prefix="/api/discovery", tags=["discovery"])

MAX_WATCHED = 300
RECHECK_AFTER = timedelta(hours=1)
RUN_EVERY_S = 120
USER_RUN_BUDGET_S = 120.0
MATCH_RUN_BUDGET_S = 30.0
MATCH_RUN_AI = 2
_last_run: dict[int, float] = {}

BOARD_URLS = {
    "greenhouse": "https://boards.greenhouse.io/{}",
    "lever": "https://jobs.lever.co/{}",
    "ashby": "https://jobs.ashbyhq.com/{}",
    "workable": "https://apply.workable.com/{}/",
    "smartrecruiters": "https://jobs.smartrecruiters.com/{}",
}


def _board_url(c: Company) -> str | None:
    if c.ats == "workday" and c.board_token and "/" in c.board_token:
        host, site = c.board_token.split("/", 1)
        return f"https://{host}.myworkdayjobs.com/{site}"
    return BOARD_URLS[c.ats].format(c.board_token) if c.ats in BOARD_URLS else None


def company_out(c: Company) -> CompanyOut:
    return CompanyOut(
        id=c.id,
        name=c.name,
        careers_url=c.careers_url,
        ats=c.ats,
        ats_label=ats.LABELS.get(c.ats or ""),
        board_token=c.board_token,
        board_url=_board_url(c),
        last_polled_at=c.last_polled_at,
        next_poll_at=c.next_poll_at,
        poll_ok=c.poll_ok,
        poll_message=c.poll_message,
        open_jobs=c.open_jobs,
    )


def _watched(db: Session, user: User) -> list[Company]:
    return list(
        db.scalars(
            select(Company)
            .join(Watch, Watch.company_id == Company.id)
            .where(Watch.user_id == user.id)
            .order_by(func.lower(Company.name))
        )
    )


# --- watch list (DISC-1) -------------------------------------------------------------------


@router.get("/companies", response_model=list[CompanyOut])
def list_companies(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [company_out(c) for c in _watched(db, user)]


def _detect(body: WatchIn, client) -> tuple[ats.AtsRef | None, str]:
    """The company's board from its link, its careers page, or its name."""
    if body.careers_url:
        ref = ats.parse_ats_url(body.careers_url)
        if ref:
            return ref, ""
        if jd.never_fetch(body.careers_url):
            return None, "LinkedIn, Naukri and Indeed pages aren't read by the app."
        if Robots(client).allowed(body.careers_url):
            try:
                resp = client.get(body.careers_url, headers={"Accept": "text/html"})
                ref = ats.parse_ats_url(str(resp.url)) or ats.find_ats_in_html(resp.text)
                if ref:
                    return ats.AtsRef(ref.ats, ref.token), ""
            except Exception:  # noqa: BLE001
                pass
    name = body.name
    if name:
        ref = ats.probe_board(name, client)
        if ref:
            return ref, ""
    return None, ""


def _watch(db: Session, user: User, company: Company, client) -> WatchResult:
    if db.scalar(select(func.count()).select_from(Watch).where(Watch.user_id == user.id)) >= (
        MAX_WATCHED
    ):
        raise HTTPException(422, f"A watch list holds up to {MAX_WATCHED} companies.")
    if db.scalar(select(Watch).where(Watch.user_id == user.id, Watch.company_id == company.id)):
        return WatchResult(company=company_out(company), message=f"{company.name} is on your list.")
    watched_before = db.scalar(select(Watch.id).where(Watch.company_id == company.id).limit(1))
    db.add(Watch(user_id=user.id, company_id=company.id))
    db.add(company)
    db.commit()
    new_jobs = 0
    if company.ats:

        def count() -> int:
            return db.scalar(
                select(func.count())
                .select_from(Match)
                .join(Job, Job.id == Match.job_id)
                .where(Match.user_id == user.id, Job.company_id == company.id)
            )

        before = count()
        last = aware(company.last_polled_at)
        # A board read only for exploring kept just the postings that fit someone.
        if last is None or not watched_before or now_utc() - last > discovery.POLL_EVERY:
            discovery.poll_company(db, company, client)
        # Another user may have polled it already: its open jobs join this user's inbox.
        # Only postings on its board: jobs from other people's alert emails stay theirs.
        on_board = exists().where(JobSource.job_id == Job.id, JobSource.source == "ats")
        for job_id in db.scalars(
            select(Job.id).where(Job.company_id == company.id, Job.closed_at.is_(None), on_board)
        ):
            ensure_match(db, user.id, job_id, "watch")
        db.commit()
        new_jobs = count() - before
        if company.poll_ok is False:
            message = (
                f"Added {company.name}, but its board couldn't be read: {company.poll_message}"
            )
        else:
            label = ats.LABELS.get(company.ats, company.ats)
            message = (
                f"Added {company.name} ({label} board, {company.open_jobs} open jobs). "
                "It's checked once a day."
            )
    else:
        message = (
            f"Added {company.name}, but no supported job board was found (Greenhouse, Lever, "
            "Ashby, Workable, SmartRecruiters or Workday), so it can't be checked. Paste the link "
            "of one of its job postings to try again."
        )
    return WatchResult(company=company_out(company), message=message, new_jobs=new_jobs)


@router.post("/companies", response_model=WatchResult, status_code=201)
def add_company(body: WatchIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    with make_client() as client:
        ref, why = _detect(body, client)
        if ref:
            name = body.name
            if not name and ref.ats == "greenhouse":
                try:
                    name = ats.greenhouse_name(ref.token, client) or ""
                except ats.BoardError:
                    name = ""
            name = name or ref.label
            company = get_company(db, name, ref.ats, ref.token)
        else:
            if not body.name:
                raise HTTPException(
                    422,
                    why
                    or "Couldn't find a job board on that page. Add the company's name too, or "
                    "paste the link of one of its job postings.",
                )
            company = find_company(db, body.name) or get_company(db, body.name)
        if body.careers_url and not company.careers_url:
            company.careers_url = body.careers_url
        return _watch(db, user, company, client)


@router.delete("/companies/{company_id}", status_code=204)
def remove_company(
    company_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    watch = db.scalar(select(Watch).where(Watch.user_id == user.id, Watch.company_id == company_id))
    if watch is None:
        raise HTTPException(404, "That company isn't on your list")
    db.delete(watch)
    # Jobs that came only from watching it, and that you haven't acted on, leave the inbox.
    for match in db.scalars(
        select(Match)
        .join(Job, Job.id == Match.job_id)
        .where(
            Match.user_id == user.id,
            Match.via == "watch",
            Match.status == "new",
            Job.company_id == company_id,
        )
    ):
        db.delete(match)
    db.commit()
    return Response(status_code=204)


@router.post("/companies/{company_id}/check", response_model=WatchResult)
def check_company(
    company_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    company = db.get(Company, company_id)
    watching = db.scalar(
        select(Watch).where(Watch.user_id == user.id, Watch.company_id == company_id)
    )
    if company is None or watching is None:
        raise HTTPException(404, "That company isn't on your list")
    if not company.ats:
        raise HTTPException(422, "This company has no supported job board to check.")
    last = aware(company.last_polled_at)
    if last and now_utc() - last < RECHECK_AFTER:
        minutes = int((now_utc() - last).total_seconds() // 60)
        raise HTTPException(429, f"Checked {minutes} min ago. Boards are checked at most hourly.")
    with make_client() as client:
        stats = discovery.poll_company(db, company, client)
    if not stats["ok"]:
        return WatchResult(company=company_out(company), message=stats["error"])
    return WatchResult(
        company=company_out(company),
        message=f"{stats['found']} open jobs, {stats['new']} new, {stats['closed']} closed.",
        new_jobs=stats["new"],
    )


# --- suggestions (DISC-6) -------------------------------------------------------------------


@router.get("/suggestions", response_model=list[SuggestionOut])
def suggestions(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Companies with a supported board where the app found jobs for you: in your alert emails,
    your job-site searches, or by exploring boards you don't watch (DISC-6, DISC-9)."""
    watched = select(Watch.company_id).where(Watch.user_id == user.id)
    dismissed = select(SuggestionDismissal.company_id).where(SuggestionDismissal.user_id == user.id)
    n_jobs = func.count(func.distinct(Job.id))
    rows = db.execute(
        select(Company, n_jobs)
        .join(Job, Job.company_id == Company.id)
        .join(Match, Match.job_id == Job.id)
        .where(
            Match.user_id == user.id,
            Match.via.in_(("alert_email", "search", "explore")),
            Match.status != "dismissed",
            Company.ats.is_not(None),
            Company.id.not_in(watched),
            Company.id.not_in(dismissed),
        )
        .group_by(Company.id)
        .order_by(n_jobs.desc(), Company.name)
        .limit(30)
    ).all()
    vias: dict[int, set[str]] = {}
    if rows:
        for cid, via in db.execute(
            select(Job.company_id, Match.via)
            .join(Match, Match.job_id == Job.id)
            .where(Match.user_id == user.id, Job.company_id.in_([c.id for c, _ in rows]))
        ):
            vias.setdefault(cid, set()).add(via)

    def how(c: Company) -> str:
        got = vias.get(c.id, set())
        if "alert_email" in got:
            return "alert"
        if "search" in got:
            return "search"
        return c.found_via if c.found_via in explore.LIST_SOURCES else "explore"

    return [SuggestionOut(company=company_out(c), alert_jobs=n, found_via=how(c)) for c, n in rows]


@router.post("/suggestions/{company_id}/watch", response_model=WatchResult, status_code=201)
def accept_suggestion(
    company_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(404, "No such company")
    with make_client() as client:
        return _watch(db, user, company, client)


@router.post("/suggestions/{company_id}/dismiss", status_code=204)
def dismiss_suggestion(
    company_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    if db.get(Company, company_id) is None:
        raise HTTPException(404, "No such company")
    if not db.scalar(
        select(SuggestionDismissal).where(
            SuggestionDismissal.user_id == user.id, SuggestionDismissal.company_id == company_id
        )
    ):
        db.add(SuggestionDismissal(user_id=user.id, company_id=company_id))
        db.commit()
    return Response(status_code=204)


# --- jobs ----------------------------------------------------------------------------------

SITE_LABELS = {
    **alerts.SITES,
    **{k: v for k, v in explore.LABELS.items() if k not in explore.LIST_SOURCES},
}


def _role_terms(db: Session, user: User) -> list[set[str]]:
    pref = db.get(Preference, user.id)
    terms: list[set[str]] = []
    for role in (pref.roles if pref else []) or []:
        for t in [role.get("title", "")] + list(role.get("synonyms") or []):
            words = set(normalize_title(t).split())
            if words:
                terms.append(words)
    return terms


def _sources(db: Session, job_ids: list[int], user: User) -> dict[int, list[JobSourceOut]]:
    out: dict[int, list[JobSourceOut]] = {}
    if not job_ids:
        return out
    rows = db.scalars(
        select(JobSource)
        .where(
            JobSource.job_id.in_(job_ids),
            or_(JobSource.user_id.is_(None), JobSource.user_id == user.id),
        )
        .order_by(JobSource.id)
    )
    for s in rows:
        label = SITE_LABELS.get(s.site, s.site)
        if s.source == "manual":
            label = "Added by you"
        elif s.source == "search":
            label = f"{label} search"
        out.setdefault(s.job_id, []).append(
            JobSourceOut(source=s.source, site=s.site, label=label, url=s.url)
        )
    return out


def _applications(db: Session, user: User, job_ids: list[int]) -> dict[int, Application]:
    if not job_ids:
        return {}
    rows = db.scalars(
        select(Application).where(Application.user_id == user.id, Application.job_id.in_(job_ids))
    )
    return {a.job_id: a for a in rows}


def _job_out(
    job: Job, company: Company, match: Match, sources: list[JobSourceOut],
    app: Application | None = None,
) -> dict:  # fmt: skip
    return dict(
        application_id=app.id if app else None,
        application_state=app.state if app else None,
        id=job.id, title=job.title, company=company.name, company_id=company.id,
        location=job.location, work_mode=job.work_mode, url=job.url, partial=job.partial,
        posted_at=job.posted_at, first_seen=job.first_seen, changed_at=job.changed_at,
        closed_at=job.closed_at, status=match.status, via=match.via, sources=sources,
        score=match.score, score_source=match.score_source, filtered=match.filtered,
        checked=match.checked, previous_score=match.previous_score,
        reasons=list(match.reasons or []),
    )  # fmt: skip


@router.get("/jobs", response_model=JobPage)
def list_jobs(
    view: str = Query("inbox", pattern="^(inbox|saved|dismissed|all)$"),
    q: str = Query("", max_length=100),
    site: str = Query("", max_length=40),
    roles_only: bool = False,
    include_closed: bool = False,
    sort: str = Query("score", pattern="^(score|newest)$"),
    min_score: int = Query(0, ge=0, le=100),
    show_filtered: bool = True,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Jobs still to decide on or apply to. Once applied to, a job is on the tracker instead."""
    stmt = (
        select(Job, Company, Match)
        .join(Match, Match.job_id == Job.id)
        .join(Company, Company.id == Job.company_id)
        .where(Match.user_id == user.id, ~states.applied_to(user.id))
    )
    if view == "inbox":
        stmt = stmt.where(Match.status.in_(("new", "shown", "saved")))
    elif view in ("saved", "dismissed"):
        stmt = stmt.where(Match.status == view)
    if not include_closed:
        stmt = stmt.where(Job.closed_at.is_(None))
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(Job.title.ilike(like), Company.name.ilike(like), Job.location.ilike(like))
        )
    if site:
        stmt = stmt.where(
            exists().where(
                JobSource.job_id == Job.id,
                JobSource.site == site,
                or_(JobSource.user_id.is_(None), JobSource.user_id == user.id),
            )
        )
    if min_score:
        stmt = stmt.where(Match.score >= min_score)
    if not show_filtered:
        stmt = stmt.where(Match.filtered.is_(False))
    if sort == "score":
        # Ruled-out jobs last, then best score first; jobs not scored yet after scored ones.
        stmt = stmt.order_by(
            Match.filtered,
            Match.score.is_(None),
            Match.score.desc(),
            Match.bonus.desc(),
            Job.first_seen.desc(),
        )
    else:
        stmt = stmt.order_by(Job.first_seen.desc(), Job.id.desc())
    terms = _role_terms(db, user) if roles_only else []
    if terms:
        # Title fit isn't expressible in SQL, so read only ids and titles to filter on, then
        # load the one page that's shown.
        ids = [
            job_id
            for job_id, title in db.execute(stmt.with_only_columns(Job.id, Job.title)).all()
            if any(t <= set(normalize_title(title).split()) for t in terms)
        ]
        total = len(ids)
        wanted = ids[offset : offset + limit]
        by_id = {r[0].id: r for r in db.execute(stmt.where(Job.id.in_(wanted))).all()}
        page = [by_id[i] for i in wanted if i in by_id]
    else:
        # Count and page in the database: on Turso every row read is billed and travels over
        # HTTP, and an inbox grows by hundreds of jobs a week.
        total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
        page = db.execute(stmt.limit(limit).offset(offset)).all()
    srcs = _sources(db, [j.id for j, _, _ in page], user)
    apps = _applications(db, user, [j.id for j, _, _ in page])
    items = [JobOut(**_job_out(j, c, m, srcs.get(j.id, []), apps.get(j.id))) for j, c, m in page]
    return JobPage(items=items, total=total)


def _owned(db: Session, user: User, job_id: int) -> tuple[Job, Company, Match]:
    row = db.execute(
        select(Job, Company, Match)
        .join(Match, Match.job_id == Job.id)
        .join(Company, Company.id == Job.company_id)
        .where(Match.user_id == user.id, Job.id == job_id)
    ).first()
    if row is None:
        raise HTTPException(404, "No such job")
    return row[0], row[1], row[2]


@router.get("/jobs/{job_id}", response_model=JobDetail)
def get_job(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    job, company, match = _owned(db, user, job_id)
    if match.status == "new":
        match.status = "shown"
        db.commit()
    srcs = _sources(db, [job.id], user)
    apps = _applications(db, user, [job.id])
    return JobDetail(
        **_job_out(job, company, match, srcs.get(job.id, []), apps.get(job.id)),
        jd_text=job.jd_text,
        parsed=_parsed(job),
    )


def _parsed(job: Job) -> dict | None:
    if not job.jd_parsed or job.partial:
        return None
    return {k: v for k, v in job.jd_parsed.items() if k not in ("v", "hash")}


@router.patch("/jobs/{job_id}", response_model=JobOut)
def set_job_status(
    job_id: int,
    body: JobStatusIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    job, company, match = _owned(db, user, job_id)
    match.status = body.status
    db.commit()
    srcs = _sources(db, [job.id], user).get(job.id, [])
    return JobOut(
        **_job_out(job, company, match, srcs, _applications(db, user, [job.id]).get(job.id))
    )


@router.post("/jobs/bulk", response_model=BulkStatusOut)
def set_jobs_status(
    body: BulkStatusIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Save, dismiss or mark read many jobs at once, in one statement (one Turso round trip)."""
    stmt = update(Match).where(Match.user_id == user.id, Match.job_id.in_(set(body.job_ids)))
    if body.only_new:
        stmt = stmt.where(Match.status == "new")
    updated = db.execute(stmt.values(status=body.status)).rowcount or 0
    db.commit()
    return BulkStatusOut(updated=updated)


MANUAL_SYSTEM = (
    "You read a job description pasted by a job seeker. Return the job title, the hiring "
    "company, the location and the work mode (remote, hybrid, onsite or empty) as written in "
    'the text, with empty strings for anything not stated. JSON only: {"title": "", '
    '"company": "", "location": "", "work_mode": ""}'
)


@router.post("/jobs", response_model=JobDetail, status_code=201)
def add_job(
    body: ManualJobIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Add a job by its link or its pasted description (DISC-7)."""
    title, company_name, location = body.title.strip(), body.company.strip(), body.location.strip()
    jd_text, work_mode, posted_at = body.jd_text.strip(), None, None
    board: ats.AtsRef | None = None
    if body.url:
        with make_client() as client:
            page = jd.read_page(body.url, client, Robots(client))
        if page:
            title = title or page.title
            company_name = company_name or page.company
            location = location or page.location
            jd_text = jd_text or page.jd_text
            work_mode, posted_at = page.work_mode, page.posted_at
            if page.ats and page.token:
                board = ats.AtsRef(page.ats, page.token)
                company_name = company_name or board.label
    if jd_text and not (title and company_name):
        conf = llm.config_for(db, user, settings)
        if conf:
            try:
                data = llm.chat_json(
                    conf, MANUAL_SYSTEM, clip(jd_text, 12000), timeout=settings.llm_timeout
                )
            except llm.LLMError:
                data = {}
            title = title or str(data.get("title") or "").strip()
            company_name = company_name or str(data.get("company") or "").strip()
            location = location or str(data.get("location") or "").strip()
            mode = str(data.get("work_mode") or "").lower()
            work_mode = work_mode or (mode if mode in ("remote", "hybrid", "onsite") else None)
    if not (title and company_name):
        if body.url and not jd_text:
            why = (
                "LinkedIn, Naukri and Indeed pages can't be read by the app."
                if jd.never_fetch(body.url)
                else "That page couldn't be read."
            )
            raise HTTPException(
                422, f"{why} Paste the job description too, or fill in the title and company."
            )
        raise HTTPException(422, "Fill in the job title and company.")

    company = get_company(
        db, company_name, board.ats if board else None, board.token if board else None
    )
    host = (body.url.split("/")[2] if body.url else "").removeprefix("www.")
    ref = body.url or "paste:" + content_hash(title, company_name, jd_text)[:24]
    result = upsert_job(
        db,
        company,
        Seen(
            source="manual",
            site=host or "pasted",
            source_ref=clip(ref, 300),
            url=body.url,
            title=title,
            location=location,
            work_mode=work_mode,
            jd_text=jd_text,
            posted_at=posted_at,
            user_id=user.id,
        ),  # fmt: skip
    )
    match, _ = ensure_match(db, user.id, result.job.id, "manual", status="saved")
    if match.status in ("new", "shown", "dismissed"):
        match.status = "saved"
    db.commit()
    job = result.job
    _read_and_score(db, user, settings, job, company)
    srcs = _sources(db, [job.id], user)
    apps = _applications(db, user, [job.id])
    return JobDetail(
        **_job_out(job, company, match, srcs.get(job.id, []), apps.get(job.id)),
        jd_text=job.jd_text,
        parsed=_parsed(job),
    )


@router.post("/jobs/page", response_model=CapturedJob)
def save_job_page(
    body: JobPageIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Save the job page the user has open, sent by the browser extension (DISC-11)."""
    got = capture.save_page(
        db, user.id, body.url, body.title, body.company, body.location, body.jd_text
    )
    job, company = got.job, got.company
    match, _ = ensure_match(db, user.id, job.id, "extension", status="saved")
    match.status = "saved"
    db.commit()
    _read_and_score(db, user, settings, job, company)
    srcs = _sources(db, [job.id], user).get(job.id, [])
    app = _applications(db, user, [job.id]).get(job.id)
    return CapturedJob(
        **_job_out(job, company, match, srcs, app),
        created=got.created,
        description_added=got.description_added,
    )


def _read_and_score(db: Session, user: User, settings: Settings, job: Job, company: Company):
    """A job the user added is read by the AI and scored right away (one AI call)."""
    conf = llm.config_for(db, user, settings) if parse.needs_parse(job) else None
    if conf:
        try:
            parse.parse_job(job, company.name, matching.asker(conf, settings))
            db.commit()
        except llm.LLMError:
            db.rollback()
    matching.score_user(db, user.id, discovery.Budget(20))


# --- status and Check now --------------------------------------------------------------------


@router.get("/status", response_model=DiscoveryStatus)
def discovery_status(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    cred = db.scalar(
        select(Credential).where(Credential.user_id == user.id, Credential.kind == "imap")
    )
    cursor = db.get(MailCursor, user.id)
    inbox = InboxStatus(
        configured=bool(cred and cred.secret_encrypted and (cred.settings or {}).get("username")),
        last_run_at=cursor.last_run_at if cursor else None,
        last_ok=cursor.last_ok if cursor else None,
        last_message=cursor.last_message if cursor else "",
        emails_read=cursor.emails_read if cursor else 0,
        alerts_parsed=cursor.alerts_parsed if cursor else 0,
        jobs_found=cursor.jobs_found if cursor else 0,
        unparsed=list(cursor.unparsed or []) if cursor else [],
    )
    adapters = []
    companies = [c for c in _watched(db, user) if c.ats]
    for kind, label in ats.LABELS.items():
        mine = [c for c in companies if c.ats == kind]
        polled = [aware(c.last_polled_at) for c in mine if c.last_polled_at]
        adapters.append(
            AdapterHealth(
                ats=kind,
                label=label,
                companies=len(mine),
                failing=sum(1 for c in mine if c.poll_ok is False),
                last_polled_at=max(polled) if polled else None,
            )
        )
    return DiscoveryStatus(
        inbox=inbox,
        adapters=adapters,
        ai_available=llm.config_for(db, user, settings) is not None,
        sources=_source_health(db, user),
        explore=_explore_health(db, user),
    )


def _source_health(db: Session, user: User) -> list[SourceHealth]:
    pref = db.get(Preference, user.id) or Preference(user_id=user.id)
    states = {
        s.source: s for s in db.scalars(select(SourceState).where(SourceState.user_id == user.id))
    }
    keys = set(
        db.scalars(
            select(Credential.kind).where(
                Credential.user_id == user.id, Credential.secret_encrypted.is_not(None)
            )
        )
    )
    out = []
    for source in (*explore.SEARCH_SOURCES, *explore.LIST_SOURCES):
        st = states.get(source)
        enabled = (
            pref.discover_search is not False
            if source not in explore.LIST_SOURCES
            else pref.discover_startups is not False and pref.discover_explore is not False
        )
        out.append(
            SourceHealth(
                source=source,
                label=explore.LABELS[source],
                enabled=enabled,
                needs_key=source in explore.NEEDS_KEY,
                has_key=source in keys,
                last_run_at=st.last_run_at if st else None,
                next_run_at=st.next_run_at if st else None,
                last_ok=st.last_ok if st else None,
                last_message=st.last_message if st else "",
                results=st.results if st else 0,
                added=st.added if st else 0,
            )
        )
    return out


def _explore_health(db: Session, user: User) -> ExploreHealth:
    pref = db.get(Preference, user.id)
    watched = select(Watch.company_id).where(Watch.user_id == user.id)
    count = func.count(Company.id)
    explored = db.scalar(select(count).where(Company.ats.is_not(None), Company.id.not_in(watched)))
    startups = db.scalar(select(count).where(Company.found_via.in_(explore.LIST_SOURCES)))
    with_board = db.scalar(
        select(count).where(Company.found_via.in_(explore.LIST_SOURCES), Company.ats.is_not(None))
    )
    jobs = db.scalar(
        select(func.count(Match.id)).where(
            Match.user_id == user.id, Match.via.in_(("search", "explore"))
        )
    )
    return ExploreHealth(
        enabled=not pref or pref.discover_explore is not False,
        companies=explored or 0,
        startups_listed=startups or 0,
        startups_with_board=with_board or 0,
        jobs=jobs or 0,
    )


@router.post("/run", response_model=RunResult)
def run_now(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Check the inbox and any due companies now, instead of waiting for the hourly run."""
    # No entry means never run. (A default of 0 would refuse the first run on a machine that
    # booted under 2 minutes ago, since the monotonic clock starts near 0 at boot.)
    last = _last_run.get(user.id)
    if last is not None and time.monotonic() - last < RUN_EVERY_S:
        raise HTTPException(429, "Checked less than 2 minutes ago. Try again shortly.")
    _last_run[user.id] = time.monotonic()
    before = db.scalar(select(func.count()).select_from(Match).where(Match.user_id == user.id))
    result = discovery.run(db, settings, USER_RUN_BUDGET_S, user=user)
    scored = matching.run(db, settings, MATCH_RUN_BUDGET_S, user=user, ai_per_key=MATCH_RUN_AI)
    after = db.scalar(select(func.count()).select_from(Match).where(Match.user_id == user.id))
    inbox = result["inbox"].get(user.id, {})
    parts = []
    if "emails" in inbox:
        parts.append(f"read {inbox['emails']} new emails")
    elif inbox.get("error"):
        parts.append(inbox["error"])
    searched = result["searches"].get(user.id, {})
    ran = [explore.LABELS[k] for k, v in searched.items() if "results" in v]
    if ran:
        found = sum(v.get("added", 0) for v in searched.values())
        parts.append(f"searched {', '.join(ran)} ({found} new jobs)")
    if result["polled"]:
        parts.append(f"checked {len(result['polled'])} companies")
    if result["jds_filled"]:
        parts.append(f"fetched {result['jds_filled']} job descriptions")
    if scored["scored"]:
        parts.append(f"scored {scored['scored']} jobs")
    if scored["ai_read"]:
        parts.append(f"the AI read {scored['ai_read']} descriptions")
    message = ("Done: " + ", ".join(parts) + ".") if parts else "Nothing was due."
    return RunResult(message=message, new_jobs=after - before)
