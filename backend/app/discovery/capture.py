"""A job page the user saved with the browser extension (DISC-11).

The extension reads the page the user has open, on their click, and sends its text here. The app
itself still never requests LinkedIn, Naukri or Indeed pages. A page of a job the app already has
from an alert email adds the full description to that job instead of making a second one.
"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.discovery import ats
from app.discovery.alerts import match_job_link
from app.discovery.store import Seen, get_company, now_utc, upsert_job
from app.discovery.text import clip, content_hash, normalize_title, work_mode_from
from app.matching.parse import MIN_JD_CHARS
from app.models import Company, Job, JobSource

_TRACKING = re.compile(r"^(utm_\w+|gclid|fbclid|msclkid|mc_[ce]id)$", re.I)


@dataclass
class Captured:
    job: Job
    company: Company
    created: bool  # the app didn't have this job
    description_added: bool  # it had the job, and the page filled in or improved its description


def identify(url: str) -> tuple[str, str, str, bool]:
    """(site, job id, clean URL, whether the id names one posting) for the open page."""
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        # Search and collection pages show one job beside the list, named in the address.
        current = (parse_qs(parts.query).get("currentJobId") or [""])[0]
        if re.fullmatch(r"\d{6,}", current):
            url = f"https://www.linkedin.com/jobs/view/{current}/"
    if hit := match_job_link(url):
        return hit[0], clip(hit[1], 300), hit[2], True
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, True) if not _TRACKING.match(k)])
    clean = urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
    ref = clean if len(clean) <= 200 else "url:" + content_hash(clean)
    return clip(host, 40), ref, clean, False


def _source(db: Session, site: str, ref: str) -> JobSource | None:
    return db.scalar(select(JobSource).where(JobSource.site == site, JobSource.source_ref == ref))


def save_page(
    db: Session, user_id: int, url: str, title: str, company: str, location: str, jd_text: str
) -> Captured:
    site, ref, clean, exact = identify(url)
    known = _source(db, site, ref)
    if known is not None and not exact:
        # Some career sites show every job at one address: another title is another job.
        job = db.get(Job, known.job_id)
        if normalize_title(job.title) != normalize_title(title):
            ref = f"{ref}#{content_hash(normalize_title(title))[:16]}"
            known = _source(db, site, ref)
    if known is not None:
        # The alert email may spell the company differently; the posting is the same one.
        row = db.get(Company, db.get(Job, known.job_id).company_id)
    else:
        board = ats.parse_ats_url(clean)
        row = get_company(db, company, board.ats, board.token) if board else None
        row = row or get_company(db, company)

    jd_text = jd_text.strip()
    partial = len(jd_text) < MIN_JD_CHARS
    result = upsert_job(
        db,
        row,
        Seen(
            source="extension",
            site=site,
            source_ref=ref,
            url=clean,
            title=title,
            location=location,
            work_mode=work_mode_from(location, title),
            jd_text=jd_text,
            user_id=user_id,
            partial=partial,
        ),  # fmt: skip
    )
    job = result.job
    added = False
    if not result.created and not partial:
        on_board = db.scalar(
            select(JobSource.id).where(JobSource.job_id == job.id, JobSource.source == "ats")
        )
        # upsert_job fills in a missing description. A fuller copy also replaces one saved
        # earlier, unless the company's own board supplied it.
        if on_board is None and len(jd_text) > len(job.jd_text):
            job.jd_text = jd_text
        added = inspect(job).attrs.jd_text.history.has_changes()
        if on_board is None and job.closed_at is not None:
            job.closed_at = None  # the user has it open
            job.last_seen = now_utc()
    return Captured(job, row, result.created, added)
