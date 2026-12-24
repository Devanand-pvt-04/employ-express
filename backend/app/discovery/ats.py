"""Adapters for public ATS job boards (DISC-1, DISC-2).

Each adapter reads one company's board through the ATS's public JSON API, without a login:

    greenhouse       boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true
    lever            api.lever.co/v0/postings/{company}?mode=json
    ashby            api.ashbyhq.com/posting-api/job-board/{company}
    workable         apply.workable.com/api/v1/widget/accounts/{company}?details=true
    smartrecruiters  api.smartrecruiters.com/v1/companies/{company}/postings
    workday          {tenant}.{shard}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs

A broken adapter raises BoardError for its company only; the others carry on.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx

from app.discovery.text import fold, html_to_text, work_mode_from


class BoardError(RuntimeError):
    """The board couldn't be read. The message is shown on the watch list."""


class BoardNotFound(BoardError):
    pass


@dataclass
class RawJob:
    external_id: str
    title: str
    url: str
    location: str = ""
    jd_text: str = ""
    work_mode: str | None = None
    posted_at: datetime | None = None
    company: str = ""
    partial: bool = False  # True when the description still has to be fetched
    extra: dict = field(default_factory=dict)


class Postings(list[RawJob]):
    """A board's postings. `complete` is False when only part of the board was read, so a
    posting that isn't here may still be open."""

    complete: bool = True


def _dt(value) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        if isinstance(value, int | float):  # Lever: milliseconds since the epoch
            return datetime.fromtimestamp(value / 1000, UTC)
        text = str(value).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except (ValueError, OverflowError, OSError):
        return None


def _get_json(client: httpx.Client, url: str, **params):
    return _json(lambda: client.get(url, params=params or None))


def _json(send: Callable[[], httpx.Response]):
    try:
        resp = send()
    except httpx.TimeoutException as exc:
        raise BoardError("The job board didn't answer in time.") from exc
    except httpx.HTTPError as exc:
        raise BoardError(f"Couldn't reach the job board ({exc.__class__.__name__}).") from exc
    if resp.status_code == 404:
        raise BoardNotFound("The job board wasn't found. Check the board name.")
    if resp.status_code == 429:
        raise BoardError("The job board asked us to slow down (HTTP 429). Will retry later.")
    if resp.status_code >= 400:
        raise BoardError(f"The job board answered with HTTP {resp.status_code}.")
    try:
        return resp.json()
    except ValueError as exc:
        raise BoardError("The job board's answer wasn't JSON.") from exc


# --- Greenhouse ---------------------------------------------------------------------------

GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards"


def _greenhouse_job(j: dict) -> RawJob:
    location = (j.get("location") or {}).get("name") or ""
    return RawJob(
        external_id=str(j.get("id")),
        title=(j.get("title") or "").strip(),
        url=j.get("absolute_url") or "",
        location=location,
        jd_text=html_to_text(j.get("content") or ""),
        work_mode=work_mode_from(location),
        posted_at=_dt(j.get("first_published") or j.get("updated_at")),
        company=j.get("company_name") or "",
    )


def greenhouse_fetch(token: str, client: httpx.Client) -> list[RawJob]:
    data = _get_json(client, f"{GREENHOUSE_API}/{token}/jobs", content="true")
    return [_greenhouse_job(j) for j in data.get("jobs") or [] if j.get("id")]


def greenhouse_name(token: str, client: httpx.Client) -> str | None:
    return (_get_json(client, f"{GREENHOUSE_API}/{token}") or {}).get("name")


def greenhouse_one(token: str, job_id: str, client: httpx.Client) -> RawJob | None:
    return _greenhouse_job(_get_json(client, f"{GREENHOUSE_API}/{token}/jobs/{job_id}"))


# --- Lever --------------------------------------------------------------------------------

LEVER_API = "https://api.lever.co/v0/postings"
_LEVER_MODES = {"remote": "remote", "hybrid": "hybrid", "on-site": "onsite", "onsite": "onsite"}


def _lever_job(j: dict) -> RawJob:
    cats = j.get("categories") or {}
    location = cats.get("location") or ", ".join(cats.get("allLocations") or [])
    parts = [j.get("description") or ""]
    for section in j.get("lists") or []:
        parts.append(f"<h3>{section.get('text', '')}</h3><ul>{section.get('content', '')}</ul>")
    parts.append(j.get("additional") or "")
    jd = html_to_text("".join(parts)) or (j.get("descriptionPlain") or "").strip()
    mode = _LEVER_MODES.get((j.get("workplaceType") or "").lower()) or work_mode_from(location)
    return RawJob(
        external_id=str(j.get("id")),
        title=(j.get("text") or "").strip(),
        url=j.get("hostedUrl") or "",
        location=location,
        jd_text=jd,
        work_mode=mode,
        posted_at=_dt(j.get("createdAt")),
    )


def lever_fetch(token: str, client: httpx.Client) -> list[RawJob]:
    data = _get_json(client, f"{LEVER_API}/{token}", mode="json")
    if not isinstance(data, list):
        raise BoardError("Lever's answer wasn't a list of postings.")
    return [_lever_job(j) for j in data if j.get("id")]


def lever_one(token: str, job_id: str, client: httpx.Client) -> RawJob | None:
    return _lever_job(_get_json(client, f"{LEVER_API}/{token}/{job_id}", mode="json"))


# --- Ashby --------------------------------------------------------------------------------

ASHBY_API = "https://api.ashbyhq.com/posting-api/job-board"
_ASHBY_MODES = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite"}


def _ashby_job(j: dict) -> RawJob:
    locations = [j.get("location") or ""]
    locations += [s.get("location") or "" for s in j.get("secondaryLocations") or []]
    location = ", ".join(x for x in locations if x)
    mode = _ASHBY_MODES.get((j.get("workplaceType") or "").lower())
    if mode is None and j.get("isRemote"):
        mode = "remote"
    jd = (j.get("descriptionPlain") or "").strip() or html_to_text(j.get("descriptionHtml") or "")
    return RawJob(
        external_id=str(j.get("id")),
        title=(j.get("title") or "").strip(),
        url=j.get("jobUrl") or "",
        location=location,
        jd_text=jd,
        work_mode=mode or work_mode_from(location),
        posted_at=_dt(j.get("publishedAt")),
    )


def ashby_fetch(token: str, client: httpx.Client) -> list[RawJob]:
    data = _get_json(client, f"{ASHBY_API}/{token}")
    return [
        _ashby_job(j) for j in data.get("jobs") or [] if j.get("isListed", True) and j.get("id")
    ]


# --- Workable -----------------------------------------------------------------------------

WORKABLE_API = "https://apply.workable.com/api/v1/widget/accounts"


def _workable_location(j: dict) -> str:
    places = j.get("locations") or [j]
    out = []
    for p in places:
        if p.get("hidden"):
            continue
        label = ", ".join(
            x for x in (p.get("city"), p.get("region") or p.get("state"), p.get("country")) if x
        )
        if label and label not in out:
            out.append(label)
    return " / ".join(out)


def _workable_job(j: dict, token: str) -> RawJob:
    location = _workable_location(j)
    remote = j.get("telecommuting") or (j.get("workplace_type") or "").lower() == "remote"
    code = j.get("shortcode") or j.get("code") or j.get("id")
    url = j.get("url") or j.get("shortlink") or f"https://apply.workable.com/{token}/j/{code}/"
    desc = j.get("full_description") or j.get("description") or ""
    return RawJob(
        external_id=str(code),
        title=(j.get("title") or "").strip(),
        url=url,
        location=location,
        jd_text=html_to_text(desc),
        work_mode="remote" if remote else work_mode_from(location, j.get("workplace_type") or ""),
        posted_at=_dt(j.get("published_on") or j.get("created_at")),
        partial=not desc,
    )


def workable_fetch(token: str, client: httpx.Client) -> list[RawJob]:
    data = _get_json(client, f"{WORKABLE_API}/{token}", details="true")
    jobs = data.get("jobs") or []
    return [_workable_job(j, token) for j in jobs if j.get("shortcode") or j.get("code")]


# --- SmartRecruiters ----------------------------------------------------------------------

SR_API = "https://api.smartrecruiters.com/v1/companies"
SR_PAGES = 10  # up to 1,000 postings per company


def _sr_location(loc: dict) -> str:
    return ", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x)


def _sr_item(j: dict, token: str) -> RawJob:
    loc = j.get("location") or {}
    location = _sr_location(loc)
    if loc.get("remote"):
        mode = "remote"
    elif loc.get("hybrid"):
        mode = "hybrid"
    else:
        mode = work_mode_from(location)
    return RawJob(
        external_id=str(j.get("id")),
        title=(j.get("name") or "").strip(),
        url=f"https://jobs.smartrecruiters.com/{token}/{j.get('id')}",
        location=location,
        work_mode=mode,
        posted_at=_dt(j.get("releasedDate")),
        company=(j.get("company") or {}).get("name") or "",
        partial=True,  # the list has no description; the JD step fetches it
    )


def smartrecruiters_fetch(token: str, client: httpx.Client) -> list[RawJob]:
    out: list[RawJob] = []
    for page in range(SR_PAGES):
        data = _get_json(client, f"{SR_API}/{token}/postings", limit="100", offset=str(page * 100))
        items = data.get("content") or []
        out += [_sr_item(j, token) for j in items if j.get("id")]
        if len(items) < 100 or len(out) >= int(data.get("totalFound") or 0):
            break
    return out


def smartrecruiters_one(token: str, job_id: str, client: httpx.Client) -> RawJob | None:
    j = _get_json(client, f"{SR_API}/{token}/postings/{job_id}")
    job = _sr_item(j, token)
    sections = ((j.get("jobAd") or {}).get("sections")) or {}
    parts = []
    for key in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
        sec = sections.get(key) or {}
        if sec.get("text"):
            parts.append(f"<h3>{sec.get('title') or ''}</h3>{sec['text']}")
    job.jd_text = html_to_text("".join(parts))
    job.url = j.get("postingUrl") or job.url
    job.partial = not job.jd_text
    return job


# --- Workday ------------------------------------------------------------------------------
#
# The JSON behind every Workday careers site. Workday doesn't document it, so missing fields
# are tolerated. A board's token is "{tenant}.{shard}/{site}" ("acme.wd5/Careers"), and a
# posting's id is its path on the site ("job/India-Bengaluru/Software-Engineer_JR123").

WD_PAGE = 20  # the most Workday gives; asking for more returns an empty list
WD_PAGES = 25  # up to 500 postings per read
_WD_HEADERS = {"Accept": "application/json", "Accept-Language": "en-US"}
_WD_TOKEN = re.compile(r"([A-Za-z0-9_-]+)\.(wd\d+)/([A-Za-z0-9_.-]+)")


def _wd_parts(token: str) -> tuple[str, str]:
    """(API base, public site) for a Workday board token."""
    m = _WD_TOKEN.fullmatch(token)
    if not m:
        raise BoardNotFound("That isn't a Workday careers site.")
    tenant, shard, site = m.groups()
    host = f"https://{tenant}.{shard}.myworkdayjobs.com"
    return f"{host}/wday/cxs/{tenant}/{site}", f"{host}/{site}"


def _wd_posted(text: str) -> datetime | None:
    """ "Posted Today", "Posted Yesterday", "Posted 5 Days Ago"; "30+ Days Ago" isn't a date."""
    text = (text or "").lower()
    days = 0 if "today" in text else 1 if "yesterday" in text else None
    if days is None and (m := re.search(r"\b(\d+) days? ago", text)):
        days = int(m.group(1))
    return None if days is None else datetime.now(UTC) - timedelta(days=days)


def _wd_facets(facets, wanted: Callable[[str], bool]) -> dict[str, list[str]]:
    """The site's own country (or else location) filter values for the places wanted."""
    found: dict[str, list[str]] = {}

    def walk(items) -> None:
        for f in items or []:
            if not isinstance(f, dict):
                continue
            param = str(f.get("facetParameter") or "")
            for v in f.get("values") or []:
                if not isinstance(v, dict):
                    continue
                if v.get("facetParameter"):
                    walk([v])
                elif (
                    re.search("location|country", param, re.I)
                    and v.get("id")
                    and wanted(str(v.get("descriptor") or ""))
                ):
                    found.setdefault(param, []).append(str(v["id"]))

    walk(facets)
    # One filter only: Workday requires a posting to match all of them.
    for param in sorted(found, key=lambda p: "country" not in p.lower()):
        return {param: found[param]}
    return {}


def _wd_place(text: str) -> str:
    """Many sites write "India - Bangalore"; the app's dedupe expects the city first."""
    parts = [p.strip() for p in str(text or "").split(" - ")]
    return f"{parts[1]}, {parts[0]}" if len(parts) == 2 and all(parts) else " - ".join(parts)


def _wd_item(j: dict, site_url: str) -> RawJob:
    path = str(j.get("externalPath") or "").lstrip("/")
    location = _wd_place(j.get("locationsText"))
    if re.fullmatch(r"\d+ locations?", location, re.I):
        location = ""  # the description step fills in which
    return RawJob(
        external_id=path,
        title=str(j.get("title") or "").strip(),
        url=f"{site_url}/{path}",
        location=location,
        work_mode=work_mode_from(location, str(j.get("remoteType") or "")),
        posted_at=_wd_posted(str(j.get("postedOn") or "")),
        partial=True,
    )


def workday_fetch(
    token: str, client: httpx.Client, wanted: Callable[[str], bool] | None = None
) -> Postings:
    """A Workday site's postings. These boards run to thousands of jobs worldwide, so with
    `wanted` only the ones in matching places are read, through the site's own filter."""
    api, site_url = _wd_parts(token)

    def page(offset: int, applied: dict) -> dict:
        body = {"appliedFacets": applied, "limit": WD_PAGE, "offset": offset, "searchText": ""}
        data = _json(lambda: client.post(f"{api}/jobs", json=body, headers=_WD_HEADERS))
        if not isinstance(data, dict):
            raise BoardError("Workday's answer wasn't a list of postings.")
        return data

    first = page(0, {})
    applied = _wd_facets(first.get("facets"), wanted) if wanted else {}
    if applied:
        first = page(0, applied)
    total = int(first.get("total") or 0)  # only the first page is sure to have it
    out = Postings()
    data = first
    for n in range(1, WD_PAGES + 1):
        items = data.get("jobPostings") or []
        out += [_wd_item(j, site_url) for j in items if j.get("externalPath")]
        if len(items) < WD_PAGE or n * WD_PAGE >= total or n == WD_PAGES:
            break
        data = page(n * WD_PAGE, applied)
    out.complete = not applied and len(out) >= total
    return out


def workday_one(token: str, job_id: str, client: httpx.Client) -> RawJob | None:
    api, site_url = _wd_parts(token)
    data = _json(lambda: client.get(f"{api}/{job_id}", headers=_WD_HEADERS))
    info = (data.get("jobPostingInfo") if isinstance(data, dict) else None) or {}
    if not info.get("title"):
        return None
    places = [info.get("location"), *(info.get("additionalLocations") or [])]
    location = " / ".join(_wd_place(p) for p in places if p)
    jd = html_to_text(info.get("jobDescription") or "")
    return RawJob(
        external_id=job_id,
        title=str(info["title"]).strip(),
        url=info.get("externalUrl") or f"{site_url}/{job_id}",
        location=location,
        jd_text=jd,
        work_mode=work_mode_from(location, str(info.get("remoteType") or "")),
        posted_at=_wd_posted(str(info.get("postedOn") or "")),
        # hiringOrganization is a legal entity ("621 Acme India Private Limited Pune Branch"),
        # so the company's name is left to the caller.
        partial=not jd,
    )


# --- registry -----------------------------------------------------------------------------

FETCHERS = {
    "greenhouse": greenhouse_fetch,
    "lever": lever_fetch,
    "ashby": ashby_fetch,
    "workable": workable_fetch,
    "smartrecruiters": smartrecruiters_fetch,
    "workday": workday_fetch,
}
LABELS = {
    "greenhouse": "Greenhouse",
    "lever": "Lever",
    "ashby": "Ashby",
    "workable": "Workable",
    "smartrecruiters": "SmartRecruiters",
    "workday": "Workday",
}


def fetch_board(
    ats: str,
    token: str,
    client: httpx.Client,
    wanted: Callable[[str], bool] | None = None,
) -> list[RawJob]:
    """A board's postings. `wanted` says whether a place matters to anyone: the big worldwide
    boards (Workday) are narrowed to those places; the others are always read whole."""
    if ats not in FETCHERS:
        raise BoardError(f"{ats} boards aren't supported.")
    if ats == "workday":
        return workday_fetch(token, client, wanted)
    return FETCHERS[ats](token, client)


def fetch_one(ats: str, token: str, job_id: str, client: httpx.Client) -> RawJob | None:
    """One posting with its full description, or None when it's gone."""
    try:
        if ats == "greenhouse":
            return greenhouse_one(token, job_id, client)
        if ats == "lever":
            return lever_one(token, job_id, client)
        if ats == "smartrecruiters":
            return smartrecruiters_one(token, job_id, client)
        if ats == "workday":
            return workday_one(token, job_id, client)
        # Ashby and Workable have no public single-job call: read the board.
        for job in fetch_board(ats, token, client):
            if job.external_id == job_id:
                return job
    except BoardNotFound:
        return None
    return None


# --- recognizing ATS links ----------------------------------------------------------------


@dataclass
class AtsRef:
    ats: str
    token: str
    job_id: str | None = None

    @property
    def label(self) -> str:
        """A readable name from the token, for when the company's own name isn't known."""
        name = self.token.split(".")[0] if self.ats == "workday" else self.token
        return name.replace("-", " ").title()


_WD_HOST = re.compile(r"([a-z0-9_-]+)\.(wd\d+)\.myworkdayjobs\.com")
_WD_LOCALE = re.compile(r"[a-z]{2}-[A-Za-z]{2}")


def _workday_ref(host: str, segs: list[str]) -> AtsRef | None:
    m = _WD_HOST.fullmatch(host)
    if not m:
        return None
    if segs[:2] == ["wday", "cxs"]:  # the API's own address
        segs = segs[3:]
    elif segs and _WD_LOCALE.fullmatch(segs[0]):
        segs = segs[1:]
    if not segs or segs[0] == "wday" or not re.fullmatch(_SLUG, segs[0]):
        return None
    path = segs[1:]
    if path[-1:] == ["apply"] or path[-2:-1] == ["apply"]:
        path = path[: path.index("apply")]
    if path[:1] == ["details"] and len(path) == 2:
        path = ["job", path[1]]
    job = "/".join(path) if path[:1] == ["job"] and len(path) >= 2 else None
    return AtsRef("workday", f"{m.group(1)}.{m.group(2)}/{segs[0]}", job)


_SLUG = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
_PATTERNS: list[tuple[str, re.Pattern]] = [
    (
        "greenhouse",
        re.compile(r"^(?:job-)?boards(?:\.eu)?\.greenhouse\.io$"),
    ),
    ("lever", re.compile(r"^jobs(?:\.eu)?\.lever\.co$")),
    ("ashby", re.compile(r"^jobs\.ashbyhq\.com$")),
    ("workable", re.compile(r"^apply\.workable\.com$")),
    ("smartrecruiters", re.compile(r"^(?:jobs|careers)\.smartrecruiters\.com$")),
]
_RESERVED = {"embed", "api", "v1", "j", "jobs", "careers", "static", "assets", "s", ""}


def parse_ats_url(url: str) -> AtsRef | None:
    """The ATS, board token and job id in a link to an ATS-hosted board or posting."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    segs = [s for s in parts.path.split("/") if s]
    query = parse_qs(parts.query)

    if host.endswith(".myworkdayjobs.com"):
        return _workday_ref(host, segs)
    if host.endswith(".workable.com") and host not in ("apply.workable.com", "www.workable.com"):
        token = host.split(".")[0]  # {company}.workable.com
        job = segs[1] if len(segs) >= 2 and segs[0] == "j" else None
        return AtsRef("workable", token, job)
    for ats, pattern in _PATTERNS:
        if not pattern.match(host):
            continue
        if ats == "greenhouse":
            if segs[:1] == ["embed"]:
                token = (query.get("for") or [""])[0]
                job = (query.get("token") or [None])[0]
                return AtsRef(ats, token, job) if token else None
            if not segs or segs[0] in _RESERVED:
                return None
            job = segs[2] if len(segs) >= 3 and segs[1] == "jobs" else None
            if job is None and query.get("gh_jid"):
                job = query["gh_jid"][0]
            return AtsRef(ats, segs[0], job)
        if not segs or segs[0] in _RESERVED or not re.fullmatch(_SLUG, segs[0]):
            return None
        token = segs[0]
        if ats == "workable":
            job = segs[2] if len(segs) >= 3 and segs[1] == "j" else None
        elif ats == "smartrecruiters":
            job = segs[1].split("-")[0] if len(segs) >= 2 else None
        else:
            job = segs[1] if len(segs) >= 2 and segs[1] not in ("apply", "application") else None
        return AtsRef(ats, token, job)
    return None


_EMBEDDED = re.compile(
    r"""(https?:)?//(?:[a-z0-9-]+\.)*(?:greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|"""
    r"""smartrecruiters\.com|myworkdayjobs\.com)/[^\s"'<>)]*""",
    re.I,
)


def find_ats_in_html(markup: str) -> AtsRef | None:
    """A careers page that embeds or links to an ATS board."""
    counts: dict[tuple[str, str], int] = {}
    for m in _EMBEDDED.finditer(markup or ""):
        link = m.group(0)
        if link.startswith("//"):
            link = "https:" + link
        ref = parse_ats_url(link.replace("&amp;", "&"))
        if ref and ref.token and ref.token.lower() not in _RESERVED:
            key = (ref.ats, ref.token)
            counts[key] = counts.get(key, 0) + 1
    if not counts:
        # Greenhouse's embed script: boards.greenhouse.io/embed/job_board/js?for=token
        if m := re.search(r"greenhouse\.io/embed/job_board/js\?for=([A-Za-z0-9_-]+)", markup or ""):
            return AtsRef("greenhouse", m.group(1))
        return None
    (ats, token), _ = max(counts.items(), key=lambda kv: kv[1])
    return AtsRef(ats, token)


def slug_candidates(name: str) -> list[str]:
    """Board names to try for a company: 'Acme Labs' -> acmelabs, acme-labs."""
    from app.discovery.text import normalize_company

    words = normalize_company(name).split()
    if not words:
        return []
    out = ["".join(words)]
    if len(words) > 1:
        out.append("-".join(words))
    return [s for s in out if len(s) >= 3]


def probe_board(name: str, client: httpx.Client) -> AtsRef | None:
    """Look for a company's board on the supported ATSs by trying likely board names.

    Greenhouse boards report their company name, which must match; the others are accepted
    when they list at least one job, to avoid empty look-alike boards.
    """
    want = fold(name)
    for slug in slug_candidates(name):
        for ats in ("greenhouse", "lever", "ashby", "workable"):
            try:
                if ats == "greenhouse":
                    board = greenhouse_name(slug, client)
                    if board and (fold(board) in want or want in fold(board)):
                        return AtsRef(ats, slug)
                    continue
                if fetch_board(ats, slug, client):
                    return AtsRef(ats, slug)
            except BoardError:
                continue
    return None
