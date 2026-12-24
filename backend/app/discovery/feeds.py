"""Job-search APIs the app queries on the user's behalf (proactive discovery, DISC-8).

Each feed takes one query (keywords, a place, a country) and returns postings as FeedJobs.
All of them are official, documented APIs with a free plan; none is a scraper:

    adzuna     api.adzuna.com/v1/api/jobs/{country}/search/1   free key (app id + app key)
    jooble     jooble.org/api/{key}                            free key, 100 requests a day
    himalayas  himalayas.app/jobs/api/search                   no key; remote jobs only

The startup list (Y Combinator companies that are hiring, published daily by the yc-oss project
as a static JSON file on GitHub) isn't a job feed: it names companies, whose boards the app then
looks for and reads like any other (see explore.py).

The company list (open-jobs-data) does the same for companies whose board is already known.

A failing feed raises FeedError; the others carry on.
"""

import csv
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from app.discovery.ats import FETCHERS, AtsRef, parse_ats_url
from app.discovery.text import clip, html_to_text, work_mode_from


class FeedError(RuntimeError):
    """The feed couldn't be read. The message is shown on the Jobs page."""


class FeedQuotaError(FeedError):
    """The feed's daily or per-minute limit was reached; try again tomorrow."""


@dataclass
class Query:
    keywords: str
    place: str = ""  # a city, or "" for the whole country
    country: str = "in"  # ISO 3166 alpha-2, lowercase


@dataclass
class FeedJob:
    external_id: str
    title: str
    company: str
    url: str
    location: str = ""
    snippet: str = ""
    work_mode: str | None = None
    posted_at: datetime | None = None
    partial: bool = True  # only a snippet; the JD step fetches the rest where it can


def _when(value) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        if isinstance(value, int | float):
            secs = value / 1000 if value > 1e11 else value
            return datetime.fromtimestamp(secs, UTC)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except (ValueError, OverflowError, OSError):
        return None


def _answer(resp: httpx.Response, name: str):
    if resp.status_code == 429:
        raise FeedQuotaError(f"{name}'s free limit for today is used up. Trying again tomorrow.")
    if resp.status_code in (401, 403):
        raise FeedError(f"{name} rejected the API key. Check it on the Setup page.")
    if resp.status_code >= 400:
        raise FeedError(f"{name} answered with HTTP {resp.status_code}.")
    try:
        return resp.json()
    except ValueError as exc:
        raise FeedError(f"{name}'s answer wasn't JSON.") from exc


def _call(name: str, fn):
    try:
        return fn()
    except httpx.TimeoutException as exc:
        raise FeedError(f"{name} didn't answer in time.") from exc
    except httpx.HTTPError as exc:
        raise FeedError(f"Couldn't reach {name} ({exc.__class__.__name__}).") from exc


# --- Adzuna -------------------------------------------------------------------------------

ADZUNA_API = "https://api.adzuna.com/v1/api/jobs"
# Countries Adzuna serves (its search API's path segment).
ADZUNA_COUNTRIES = {
    "at", "au", "be", "br", "ca", "ch", "de", "es", "fr", "gb", "in", "it", "mx", "nl", "nz",
    "pl", "sg", "us", "za",
}  # fmt: skip


def adzuna_search(
    q: Query, app_id: str, app_key: str, client: httpx.Client, max_days_old: int = 7
) -> list[FeedJob]:
    if q.country not in ADZUNA_COUNTRIES:
        raise FeedError(f"Adzuna doesn't cover the country code '{q.country}'.")
    params = {
        "app_id": app_id,
        "app_key": app_key,
        "what": q.keywords,
        "results_per_page": "50",
        "max_days_old": str(max_days_old),
        "sort_by": "date",
        "content-type": "application/json",
    }
    if q.place:
        params["where"] = q.place
    resp = _call("Adzuna", lambda: client.get(f"{ADZUNA_API}/{q.country}/search/1", params=params))
    data = _answer(resp, "Adzuna")
    out = []
    for r in data.get("results") or []:
        if not r.get("id") or not r.get("title"):
            continue
        location = (r.get("location") or {}).get("display_name") or ""
        out.append(
            FeedJob(
                external_id=str(r["id"]),
                title=html_to_text(r["title"]),
                company=((r.get("company") or {}).get("display_name") or "").strip(),
                url=r.get("redirect_url") or "",
                location=location,
                snippet=html_to_text(r.get("description") or ""),
                work_mode=work_mode_from(f"{location} {r.get('title', '')}"),
                posted_at=_when(r.get("created")),
            )
        )
    return out


# --- Jooble -------------------------------------------------------------------------------


def jooble_search(q: Query, key: str, host: str, client: httpx.Client) -> list[FeedJob]:
    host = (host or "jooble.org").strip().removeprefix("https://").strip("/")
    body = {"keywords": q.keywords, "location": q.place or "", "page": "1"}
    resp = _call("Jooble", lambda: client.post(f"https://{host}/api/{key}", json=body))
    data = _answer(resp, "Jooble")
    out = []
    for r in data.get("jobs") or []:
        if not r.get("id") or not r.get("title"):
            continue
        location = r.get("location") or ""
        out.append(
            FeedJob(
                external_id=str(r["id"]),
                title=html_to_text(r["title"]),
                company=(r.get("company") or "").strip(),
                url=r.get("link") or "",
                location=location,
                snippet=html_to_text(r.get("snippet") or ""),
                work_mode=work_mode_from(f"{location} {r.get('type', '')}"),
                posted_at=_when(r.get("updated")),
            )
        )
    return out


# --- Himalayas (remote jobs) --------------------------------------------------------------

HIMALAYAS_API = "https://himalayas.app/jobs/api/search"


def himalayas_search(q: Query, client: httpx.Client, key: str = "") -> list[FeedJob]:
    """Remote jobs open to people living in q.country (worldwide ones included)."""
    params = {"q": q.keywords, "sort": "recent", "page": "1"}
    if q.country:
        params["country"] = q.country.upper()
    headers = {"Authorization": f"Bearer {key}"} if key else None
    resp = _call("Himalayas", lambda: client.get(HIMALAYAS_API, params=params, headers=headers))
    data = _answer(resp, "Himalayas")
    out = []
    for r in data.get("jobs") or []:
        if not r.get("title") or not r.get("companyName"):
            continue
        places = r.get("locationRestrictions") or []
        location = "Remote" + (f" ({', '.join(places[:4])})" if places else "")
        # The full description is in the feed, and the apply link often is the company's ATS.
        jd = html_to_text(r.get("description") or "")
        out.append(
            FeedJob(
                external_id=str(r.get("guid") or r.get("applicationLink")),
                title=r["title"].strip(),
                company=r["companyName"].strip(),
                url=r.get("applicationLink") or r.get("guid") or "",
                location=location,
                snippet=clip(jd, 20000) or html_to_text(r.get("excerpt") or ""),
                work_mode="remote",
                posted_at=_when(r.get("pubDate")),
                partial=not jd,
            )
        )
    return out


# --- startup list -------------------------------------------------------------------------

# yc-oss/api republishes Y Combinator's public company directory every day. The same file is
# served at yc-oss.github.io/api/companies/hiring.json.
STARTUPS_URL = "https://raw.githubusercontent.com/yc-oss/api/main/companies/hiring.json"


@dataclass
class Startup:
    name: str
    website: str
    locations: str
    regions: list[str]
    team_size: int | None
    slug: str


def hiring_startups(client: httpx.Client) -> list[Startup]:
    resp = _call("The startup list", lambda: client.get(STARTUPS_URL))
    data = _answer(resp, "The startup list")
    if not isinstance(data, list):
        raise FeedError("The startup list wasn't a list.")
    out = []
    for c in data:
        if not isinstance(c, dict) or not c.get("name") or c.get("status") not in (None, "Active"):
            continue
        if c.get("isHiring") is False:
            continue
        out.append(
            Startup(
                name=str(c["name"]).strip(),
                website=str(c.get("website") or "").strip(),
                locations=str(c.get("all_locations") or ""),
                regions=[str(r) for r in c.get("regions") or []],
                team_size=c.get("team_size") if isinstance(c.get("team_size"), int) else None,
                slug=str(c.get("slug") or ""),
            )
        )
    return out


# --- company list -------------------------------------------------------------------------

# github.com/ConorsCode/open-jobs-data (MIT) reads the public boards of a few hundred tech
# companies every day. companies.json names each one's board; jobs.csv says where each posting
# is, which tells who is hiring in a country.
COMPANY_LIST = "https://raw.githubusercontent.com/ConorsCode/open-jobs-data/main"


@dataclass
class ListedCompany:
    name: str
    ref: AtsRef


def _listed_ref(c: dict) -> AtsRef | None:
    platform = c.get("platform")
    if platform not in FETCHERS:
        return None
    if platform == "workday":
        w = c.get("workday") or {}
        if not (w.get("tenant") and w.get("shard") and w.get("site")):
            return None
        return AtsRef("workday", f"{w['tenant']}.{w['shard']}/{w['site']}")
    return AtsRef(platform, str(c["slug"])) if c.get("slug") else None


def companies_hiring(
    client: httpx.Client, places: dict[str, Callable[[str], bool]]
) -> dict[str, list[ListedCompany]]:
    """Listed companies with a readable board and an open posting in each country asked for.
    `places` maps a country to a test of whether a location is in it."""
    name = "The company list"
    data = _answer(_call(name, lambda: client.get(f"{COMPANY_LIST}/companies.json")), name)
    if not isinstance(data, list):
        raise FeedError("The company list wasn't a list.")
    refs = {
        str(c["name"]): ref
        for c in data
        if isinstance(c, dict) and c.get("name") and (ref := _listed_ref(c))
    }
    hiring: dict[str, set[str]] = {country: set() for country in places}

    def scan() -> None:
        # Several MB: read line by line, so it never sits in memory whole.
        with client.stream("GET", f"{COMPANY_LIST}/data/jobs.csv") as resp:
            if resp.status_code != 200:
                raise FeedError(f"{name} answered with HTTP {resp.status_code}.")
            for row in csv.DictReader(resp.iter_lines()):
                company = row.get("company") or ""
                if company not in refs:
                    continue
                # Workday rows may say "5 Locations", but their id is a path naming the first.
                where = f"{row.get('locations') or ''} {row.get('jobId') or ''}"
                for country, inside in places.items():
                    if company not in hiring[country] and inside(where):
                        hiring[country].add(company)

    _call(name, scan)
    return {
        country: [ListedCompany(n, refs[n]) for n in sorted(names)]
        for country, names in hiring.items()
    }


def ats_of(url: str):
    """The ATS board behind a feed's apply link, if it is one."""
    return parse_ats_url(url) if url else None
