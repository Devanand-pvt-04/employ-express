"""Saving discovered jobs: companies, dedupe across sources (DISC-5) and per-user inbox rows."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.discovery.text import clip, content_hash, dedupe_key, normalize_company
from app.models import Company, Job, JobSource, Match, Watch


def now_utc() -> datetime:
    return datetime.now(UTC)


def aware(dt: datetime | None) -> datetime | None:
    """SQLite hands datetimes back without a timezone; they were stored in UTC."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def find_company(db: Session, name: str) -> Company | None:
    norm = normalize_company(name)
    if not norm:
        return None
    rows = list(db.scalars(select(Company).where(Company.normalized_name == norm)))
    # Prefer the one with a known board.
    rows.sort(key=lambda c: (c.ats is None, c.id))
    return rows[0] if rows else None


def get_company(
    db: Session, name: str, ats: str | None = None, token: str | None = None
) -> Company:
    """The shared company row for a board, else by normalized name; created when missing."""
    if ats and token:
        company = db.scalar(select(Company).where(Company.ats == ats, Company.board_token == token))
        if company:
            return company
        named = find_company(db, name) if name else None
        if named and named.ats is None:
            named.ats, named.board_token = ats, token
            return named
    else:
        named = find_company(db, name)
        if named:
            return named
    company = Company(
        name=clip(name or token or "Unknown", 200),
        normalized_name=normalize_company(name or token or "unknown"),
        ats=ats,
        board_token=token,
    )
    db.add(company)
    db.flush()
    return company


@dataclass
class Seen:
    """A posting as one source sees it."""

    source: str  # ats / alert_email / manual
    site: str
    source_ref: str
    url: str
    title: str
    location: str = ""
    work_mode: str | None = None
    jd_text: str = ""
    posted_at: datetime | None = None
    user_id: int | None = None
    partial: bool = False  # jd_text is only a snippet (an alert email's), not the description


@dataclass
class Upserted:
    job: Job
    created: bool = False  # a new job
    new_source: bool = False  # a known job, seen in this source for the first time
    changed: bool = False  # the posting's title, location or description changed


def _dedupe_candidate(db: Session, company: Company, key: str) -> Job | None:
    prefix = key.rsplit("|", 1)[0] + "|"
    rows = list(
        db.scalars(
            select(Job)
            .where(Job.company_id == company.id, Job.dedupe_key.startswith(prefix, autoescape=True))
            .order_by(Job.closed_at.is_not(None), Job.id.desc())
        )
    )
    exact = [j for j in rows if j.dedupe_key == key]
    if exact:
        return exact[0]
    loc = key.rsplit("|", 1)[1]
    # One side has no location (alerts often leave it out): same company and title is enough,
    # as long as that doesn't pick between several open postings.
    loose = [j for j in rows if (not loc) or j.dedupe_key == prefix]
    return loose[0] if len(loose) == 1 else None


def upsert_job(db: Session, company: Company, seen: Seen, now: datetime | None = None) -> Upserted:
    now = now or now_utc()
    src = db.scalar(
        select(JobSource).where(
            JobSource.site == seen.site, JobSource.source_ref == seen.source_ref
        )
    )
    result: Upserted
    if src is not None:
        job = db.get(Job, src.job_id)
        src.seen_at = now
        src.url = seen.url or src.url
        result = Upserted(job=job)
    else:
        key = dedupe_key(company.name, seen.title, seen.location)
        job = _dedupe_candidate(db, company, key)
        if job is None:
            job = Job(
                company_id=company.id,
                title=clip(seen.title, 300),
                location=clip(seen.location, 300),
                work_mode=seen.work_mode,
                url=seen.url,
                jd_text=seen.jd_text,
                partial=seen.partial or not seen.jd_text,
                dedupe_key=key,
                content_hash=content_hash(seen.title, seen.location, seen.jd_text),
                posted_at=seen.posted_at,
                first_seen=now,
                last_seen=now,
            )
            db.add(job)
            db.flush()
            result = Upserted(job=job, created=True)
        else:
            result = Upserted(job=job, new_source=True)
        db.add(
            JobSource(
                job_id=job.id,
                source=seen.source,
                site=seen.site,
                source_ref=seen.source_ref,
                url=seen.url,
                user_id=seen.user_id,
                first_seen=now,
                seen_at=now,
            )
        )
        db.flush()  # sessions don't autoflush; the next lookup must see this source
    job = result.job
    job.last_seen = now
    if not result.created:
        if seen.source == "ats":
            # The company's own board is the most reliable copy of the posting.
            digest = content_hash(seen.title, seen.location, seen.jd_text)
            if job.closed_at is not None:
                job.closed_at = None
                result.changed = True
            if seen.jd_text and not seen.partial and digest != job.content_hash:
                if job.content_hash and not job.partial:
                    result.changed = True
                    job.changed_at = now
                job.title = clip(seen.title, 300) or job.title
                job.location = clip(seen.location, 300) or job.location
                job.jd_text, job.partial, job.content_hash = seen.jd_text, False, digest
            job.url = seen.url or job.url
        elif seen.jd_text and job.partial and (not seen.partial or not job.jd_text):
            job.jd_text, job.partial = seen.jd_text, seen.partial
        job.location = job.location or clip(seen.location, 300)
        job.work_mode = job.work_mode or seen.work_mode
        job.posted_at = job.posted_at or seen.posted_at
    return result


def ensure_match(
    db: Session, user_id: int, job_id: int, via: str, status: str = "new"
) -> tuple[Match, bool]:
    match = db.scalar(select(Match).where(Match.user_id == user_id, Match.job_id == job_id))
    if match:
        return match, False
    match = Match(user_id=user_id, job_id=job_id, via=via, status=status)
    db.add(match)
    db.flush()
    return match, True


def watchers(db: Session, company_id: int) -> list[int]:
    return list(db.scalars(select(Watch.user_id).where(Watch.company_id == company_id)))


def backoff(fail_count: int) -> timedelta:
    """2 h, 6 h, 18 h, 54 h, then a week at most between retries of a failing board."""
    return timedelta(hours=min(2 * 3 ** max(fail_count - 1, 0), 168))
