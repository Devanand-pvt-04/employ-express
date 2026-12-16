"""Full job descriptions from posting links (DISC-4).

ATS postings come from the ATS's API. Other public pages are read only where robots.txt allows,
from the schema.org JobPosting data that job pages embed for search engines. LinkedIn and Naukri
pages are never fetched; their jobs keep the alert snippet and stay marked partial.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.discovery.ats import BoardError, RawJob, fetch_one, find_ats_in_html, parse_ats_url
from app.discovery.http import Robots
from app.discovery.text import html_to_text, work_mode_from
from app.models import Job, JobSource

NEVER_FETCH = ("linkedin.com", "naukri.com", "indeed.com", "indeed.co.in")
MAX_ATTEMPTS = 3
ATS_SITES = ("greenhouse", "lever", "ashby", "workable", "smartrecruiters")


def never_fetch(url: str) -> bool:
    host = re.sub(r"^https?://", "", url or "").split("/")[0].lower()
    return any(host == d or host.endswith("." + d) for d in NEVER_FETCH)


@dataclass
class PageJob:
    title: str = ""
    company: str = ""
    location: str = ""
    jd_text: str = ""
    work_mode: str | None = None
    posted_at: datetime | None = None
    expired: bool = False
    ats_job: RawJob | None = None  # the page pointed at an ATS posting
    ats: str | None = None
    token: str | None = None


def _walk(node):
    if isinstance(node, list):
        for item in node:
            yield from _walk(item)
    elif isinstance(node, dict):
        yield node
        if "@graph" in node:
            yield from _walk(node["@graph"])


def _is_posting(node: dict) -> bool:
    kind = node.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    return "JobPosting" in kinds


def _place(loc) -> str:
    out = []
    for item in loc if isinstance(loc, list) else [loc]:
        if not isinstance(item, dict):
            continue
        addr = item.get("address") or {}
        if isinstance(addr, str):
            out.append(addr)
            continue
        country = addr.get("addressCountry")
        if isinstance(country, dict):
            country = country.get("name")
        parts = [addr.get("addressLocality"), addr.get("addressRegion"), country]
        label = ", ".join(str(p) for p in parts if p)
        if label and label not in out:
            out.append(label)
    return " / ".join(out)


def _date(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def job_from_jsonld(markup: str) -> PageJob | None:
    soup = BeautifulSoup(markup, "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except ValueError:
            continue
        for node in _walk(data):
            if not _is_posting(node):
                continue
            org = node.get("hiringOrganization") or {}
            location = _place(node.get("jobLocation"))
            remote = str(node.get("jobLocationType") or "").upper() == "TELECOMMUTE"
            valid = _date(node.get("validThrough"))
            return PageJob(
                title=html_to_text(str(node.get("title") or "")),
                company=str(org.get("name") or "") if isinstance(org, dict) else str(org),
                location=location or ("Remote" if remote else ""),
                jd_text=html_to_text(str(node.get("description") or "")),
                work_mode="remote" if remote else work_mode_from(location),
                posted_at=_date(node.get("datePosted")),
                expired=bool(valid and valid < datetime.now(UTC)),
            )
    return None


def read_page(url: str, client: httpx.Client, robots: Robots) -> PageJob | None:
    """What a public job page says about its posting, or None if it can't be read."""
    ref = parse_ats_url(url)
    if ref and ref.job_id:
        try:
            raw = fetch_one(ref.ats, ref.token, ref.job_id, client)
        except BoardError:
            raw = None
        if raw:
            return PageJob(
                title=raw.title, company=raw.company, location=raw.location, jd_text=raw.jd_text,
                work_mode=raw.work_mode, posted_at=raw.posted_at, ats_job=raw, ats=ref.ats,
                token=ref.token,
            )  # fmt: skip
        return None
    if never_fetch(url) or not robots.allowed(url):
        return None
    try:
        resp = client.get(url, headers={"Accept": "text/html"})
    except httpx.HTTPError:
        return None
    if resp.status_code == 404 or resp.status_code == 410:
        return PageJob(expired=True)
    if resp.status_code != 200 or "html" not in resp.headers.get("content-type", "html"):
        return None
    final = str(resp.url)
    if final != url and (moved := parse_ats_url(final)) and moved.job_id:
        return read_page(final, client, robots)
    page = job_from_jsonld(resp.text)
    if page is None:
        # A company page that embeds an ATS posting (for example ?gh_jid=123).
        ref = find_ats_in_html(resp.text)
        gh = re.search(r"[?&]gh_jid=(\d+)", url)
        if ref and gh and ref.ats == "greenhouse":
            return read_page(
                f"https://boards.greenhouse.io/{ref.token}/jobs/{gh.group(1)}", client, robots
            )
    return page


def fill_jd(db: Session, job: Job, client: httpx.Client, robots: Robots) -> bool:
    """Try once to replace a partial job's snippet with the full description."""
    job.jd_fetch_attempts += 1
    sources = list(db.scalars(select(JobSource).where(JobSource.job_id == job.id)))
    for src in sources:
        if src.site in ATS_SITES and ":" in src.source_ref:
            token, job_id = src.source_ref.split(":", 1)
            try:
                raw = fetch_one(src.site, token, job_id, client)
            except BoardError:
                continue
            if raw and raw.jd_text:
                job.jd_text, job.partial = raw.jd_text, False
                job.url = raw.url or job.url
                return True
    urls = [job.url] + [s.url for s in sources if s.url and s.url != job.url]
    for url in urls:
        if not url:
            continue
        page = read_page(url, client, robots)
        if page and page.jd_text:
            job.jd_text, job.partial = page.jd_text, False
            job.location = job.location or page.location
            job.work_mode = job.work_mode or page.work_mode
            job.posted_at = job.posted_at or page.posted_at
            return True
    return False
