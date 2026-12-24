"""Proactive discovery (DISC-8 to DISC-10): finding jobs the user didn't point the app at.

Job sites and aggregators find jobs in three ways, and the app does a small, polite version of
each, within free API limits:

1. Search (DISC-8). Query job-search APIs with the user's target roles and locations, as a job
   alert would: Adzuna and Jooble (each needs a free key) and Himalayas for remote jobs (no
   key). Every source runs at most once a day per user, a few queries each.
2. Explore (DISC-9). ATS-crawling job sites keep a large list of companies and read each one's
   public board every day. Here the list grows from what the app comes across: companies in
   alert emails and search results whose board was found, companies anyone watches, and
   startups from a public list. Their boards are read once a day like watched ones, but only
   postings whose title fits a target role, and that no hard filter rules out, join the inbox.
3. Seed (DISC-10). Y Combinator's directory of hiring startups, filtered to the user's country
   (and fully remote ones, when remote work is wanted), adds companies to explore. Their boards
   are looked for on their website, then by name, a few companies an hour. A second public
   list, of tech companies whose boards are already known, adds the ones with open postings
   in the user's country.

Everything found goes through the same dedupe, scoring and digest as jobs from watched
companies and alerts. Nothing here touches LinkedIn, Naukri or Indeed.
"""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.discovery import feeds
from app.discovery.ats import RawJob
from app.discovery.store import (
    Seen,
    aware,
    backoff,
    ensure_match,
    find_company,
    get_company,
    now_utc,
    upsert_job,
)
from app.discovery.text import clip, fold, normalize_company, normalize_title
from app.matching.score import (
    _COUNTRY_CITIES,
    _GENERIC_TITLE_WORDS,
    Profile,
    _place,
    load_profile,
    score_job,
)
from app.models import Company, Credential, Job, Match, Preference, SourceState, User, Watch
from app.security import EncryptionKeyMissing, decrypt_secret

log = logging.getLogger("employexpress.discovery")

SEARCH_EVERY = timedelta(hours=24)
STARTUPS_EVERY = timedelta(days=7)
MAX_ROLES = 3  # target roles searched for, in the order they're listed in Preferences
MAX_PLACES = 3  # locations searched in
EXPLORE_ADD_PER_POLL = 25  # most jobs one board adds to one user's inbox in one read
MAX_NEW_STARTUPS = 300

SEARCH_SOURCES = ("adzuna", "jooble", "himalayas")
LABELS = {
    "adzuna": "Adzuna",
    "jooble": "Jooble",
    "himalayas": "Himalayas",
    "startups": "Startup list (Y Combinator)",
    "companies": "Company list (open-jobs-data)",
}
# Public lists that name companies rather than jobs.
LIST_SOURCES = ("startups", "companies")
# Which sources need a key from the Setup page.
NEEDS_KEY = {"adzuna", "jooble"}

# Country codes to the names the startup list uses for regions.
COUNTRY_NAMES = {
    "in": "India", "us": "United States of America", "gb": "United Kingdom", "ca": "Canada",
    "de": "Germany", "fr": "France", "sg": "Singapore", "au": "Australia", "nl": "Netherlands",
    "es": "Spain", "br": "Brazil", "mx": "Mexico", "ae": "United Arab Emirates", "se": "Sweden",
    "ch": "Switzerland", "ie": "Ireland", "id": "Indonesia", "pk": "Pakistan", "ng": "Nigeria",
}  # fmt: skip
# Other ways postings write a country.
_COUNTRY_ALIASES = {
    "us": ("united states", "usa"),
    "gb": ("uk", "england", "scotland"),
    "ae": ("uae",),
}
_REMOTE_WORDS = {"remote", "anywhere", "work from home", "wfh"}


# --- who wants what -------------------------------------------------------------------------


@dataclass
class Seeker:
    """One user's proactive-discovery settings and scoring profile, loaded once per run."""

    user_id: int
    pref: Preference
    profile: Profile

    @property
    def can_search(self) -> bool:
        return bool(self.pref.discover_search and self.profile.roles)

    @property
    def can_explore(self) -> bool:
        return bool(self.pref.discover_explore and self.profile.roles)


@dataclass
class Seekers:
    by_user: dict[int, Seeker] = field(default_factory=dict)

    def get(self, db: Session, user_id: int) -> Seeker:
        if user_id not in self.by_user:
            pref = db.get(Preference, user_id) or Preference(user_id=user_id)
            for name in ("discover_search", "discover_explore", "discover_startups"):
                if getattr(pref, name) is None:
                    setattr(pref, name, True)
            pref.search_country = pref.search_country or "in"
            self.by_user[user_id] = Seeker(user_id, pref, load_profile(db, user_id))
        return self.by_user[user_id]

    def explorers(self, db: Session, company_id: int) -> list[Seeker]:
        """Users who explore, minus those who watch this company (they get every posting)."""
        watching = set(db.scalars(select(Watch.user_id).where(Watch.company_id == company_id)))
        out = []
        for uid in db.scalars(select(User.id)):
            if uid in watching:
                continue
            seeker = self.get(db, uid)
            if seeker.can_explore:
                out.append(seeker)
        return out


def in_country(code: str) -> Callable[[str], bool]:
    """A test of whether a posting's location names the country, or a city known to be in it."""
    country = fold(COUNTRY_NAMES.get(code, ""))
    names = {country, *_COUNTRY_ALIASES.get(code, ()), *_COUNTRY_CITIES.get(country, ())} - {""}
    if not names:
        return lambda _text: False
    pattern = re.compile(rf"\b(?:{'|'.join(map(re.escape, sorted(names)))})\b")
    return lambda text: bool(pattern.search(_place(text)))


def places_wanted(db: Session, seekers: Seekers) -> Callable[[str], bool]:
    """Whether a location is in any user's country, for narrowing very large boards."""
    codes = {seekers.get(db, uid).pref.search_country for uid in db.scalars(select(User.id))}
    tests = [in_country(c) for c in codes]
    return lambda text: any(t(text) for t in tests)


def anyone_explores(db: Session) -> bool:
    seekers = Seekers()
    return any(seekers.get(db, uid).can_explore for uid in db.scalars(select(User.id)))


# --- the relevance gate -------------------------------------------------------------------


def title_fits(profile: Profile, title: str) -> bool:
    """The title has every word of a target role, or a distinctive one ("Backend" for
    "Backend Engineer"). Roles of only generic words ("Software Engineer") need them all."""
    words = set(normalize_title(title).split())
    for _, role in profile.roles:
        if role <= words or (role - _GENERIC_TITLE_WORDS) & words:
            return True
    return False


def fits(profile: Profile, title: str, location: str, work_mode: str | None, text: str,
         company: str) -> bool:  # fmt: skip
    """Whether a posting the user didn't ask about is worth a place in their inbox: its title
    fits a target role and no hard filter (excluded company or keyword, location, work mode,
    experience) rules it out. The fit score decides the rest."""
    if not profile.roles or not title_fits(profile, title):
        return False
    job = Job(title=title, location=location, work_mode=work_mode, jd_text=text, partial=True)
    return not score_job(profile, job, Company(name=company)).filtered


# --- explore: reading boards for users who don't watch them (DISC-9) ----------------------


def match_explorers(
    db: Session, company: Company, raws: list[tuple[RawJob, Job]], seekers: Seekers
) -> int:
    """Put the postings that fit each exploring user into their inbox. Returns how many."""
    added = 0
    for seeker in seekers.explorers(db, company.id):
        have = set(
            db.scalars(
                select(Match.job_id)
                .join(Job, Job.id == Match.job_id)
                .where(Match.user_id == seeker.user_id, Job.company_id == company.id)
            )
        )
        n = 0
        for raw, job in raws:
            if job.id in have or n >= EXPLORE_ADD_PER_POLL:
                continue
            if fits(seeker.profile, raw.title, raw.location, raw.work_mode, raw.jd_text,
                    company.name):  # fmt: skip
                ensure_match(db, seeker.user_id, job.id, "explore")
                n += 1
        added += n
    return added


def wanted_by_anyone(company: Company, raw: RawJob, explorers: list[Seeker]) -> bool:
    return any(
        fits(s.profile, raw.title, raw.location, raw.work_mode, raw.jd_text, company.name)
        for s in explorers
    )


def explore_due(db: Session, limit: int) -> list[Company]:
    """Companies with a board that nobody watches, due for their daily read."""
    now = now_utc()
    watched = select(Watch.company_id)
    rows = db.scalars(
        select(Company)
        .where(Company.ats.is_not(None), Company.id.not_in(watched))
        .order_by(Company.next_poll_at.is_not(None), Company.next_poll_at)
        .limit(limit * 3)
    )
    return [c for c in rows if c.next_poll_at is None or aware(c.next_poll_at) <= now][:limit]


# --- search (DISC-8) ------------------------------------------------------------------------


def places(pref: Preference) -> list[str]:
    """The locations to search in: cities or regions, not "Remote"; [""] means the country."""
    out = [p.strip() for p in pref.locations or [] if fold(p) not in _REMOTE_WORDS and p.strip()]
    country = COUNTRY_NAMES.get(pref.search_country or "", "")
    out = [p for p in out if fold(p) != fold(country)]
    return out[:MAX_PLACES] or [""]


def role_queries(pref: Preference) -> list[str]:
    return [r.get("title", "").strip() for r in (pref.roles or []) if r.get("title")][:MAX_ROLES]


def plan(source: str, pref: Preference) -> list[feeds.Query]:
    country = (pref.search_country or "in").lower()
    roles = role_queries(pref)
    if source == "himalayas":
        return [feeds.Query(r, "", country) for r in roles]
    return [feeds.Query(r, p, country) for r in roles for p in places(pref)]


def _state(db: Session, user_id: int, source: str) -> SourceState:
    state = db.scalar(
        select(SourceState).where(SourceState.user_id == user_id, SourceState.source == source)
    )
    if state is None:
        state = SourceState(
            user_id=user_id, source=source, last_message="", fail_count=0, results=0, added=0
        )
        db.add(state)
        db.flush()
    return state


def _cred(db: Session, user_id: int, kind: str, settings: Settings) -> tuple[dict, str] | None:
    cred = db.scalar(
        select(Credential).where(Credential.user_id == user_id, Credential.kind == kind)
    )
    if cred is None or not cred.secret_encrypted:
        return None
    try:
        return dict(cred.settings or {}), decrypt_secret(cred.secret_encrypted, settings)
    except EncryptionKeyMissing:
        return None


def remote_wanted(seeker: Seeker) -> bool:
    return seeker.profile.remote_ok and (
        not seeker.pref.work_modes or "remote" in (seeker.pref.work_modes or [])
    )


def _company_for(db: Session, fj: feeds.FeedJob, found_via: str) -> Company | None:
    name = fj.company.strip()
    ref = feeds.ats_of(fj.url)
    if not name and not ref:
        return None
    newest = db.scalar(select(func.max(Company.id))) or 0
    company = get_company(db, name, ref.ats if ref else None, ref.token if ref else None)
    if company.id > newest:
        company.found_via = found_via
    return company


def save_results(
    db: Session, seeker: Seeker, source: str, jobs: list[feeds.FeedJob]
) -> tuple[int, int]:
    """Store a search's results; the ones that fit join the inbox. Returns (results, added)."""
    added = 0
    for fj in jobs:
        if not fj.title or not fj.url:
            continue
        if not fits(seeker.profile, fj.title, fj.location, fj.work_mode, fj.snippet,
                    fj.company):  # fmt: skip
            continue
        company = _company_for(db, fj, "search")
        if company is None:
            continue
        result = upsert_job(
            db,
            company,
            Seen(
                source="search",
                site=source,
                source_ref=clip(fj.external_id, 300),
                url=fj.url,
                title=fj.title,
                location=fj.location,
                work_mode=fj.work_mode,
                jd_text=fj.snippet,
                posted_at=fj.posted_at,
                user_id=seeker.user_id,
                partial=fj.partial,
            ),  # fmt: skip
        )
        _, created = ensure_match(db, seeker.user_id, result.job.id, "search")
        added += created
    return len(jobs), added


def _run_source(
    db: Session, seeker: Seeker, source: str, settings: Settings, client: httpx.Client
) -> dict:
    queries = plan(source, seeker.pref)
    if source == "adzuna":
        cred = _cred(db, seeker.user_id, "adzuna", settings)
        if cred is None:
            return {"skipped": "Add a free Adzuna key on the Setup page to search Adzuna."}
        conf, key = cred
        app_id = str(conf.get("app_id") or "")

        def search(q):
            return feeds.adzuna_search(q, app_id, key, client)
    elif source == "jooble":
        cred = _cred(db, seeker.user_id, "jooble", settings)
        if cred is None:
            return {"skipped": "Add a free Jooble key on the Setup page to search Jooble."}
        conf, key = cred
        host = str(conf.get("host") or "")

        def search(q):
            return feeds.jooble_search(q, key, host, client)
    else:
        if not remote_wanted(seeker):
            return {"skipped": "Searched only when remote work is one of your work modes."}

        def search(q):
            return feeds.himalayas_search(q, client)

    results = added = 0
    for q in queries:
        jobs = search(q)
        r, a = save_results(db, seeker, source, jobs)
        results, added = results + r, added + a
        db.commit()
    return {"results": results, "added": added, "queries": len(queries)}


def run_searches(
    db: Session, user: User, settings: Settings, client: httpx.Client, seekers: Seekers,
    force: bool = False,
) -> dict:  # fmt: skip
    """Run each search source that's due for this user. Returns {source: summary}."""
    seeker = seekers.get(db, user.id)
    out: dict[str, dict] = {}
    if not seeker.can_search:
        return out
    now = now_utc()
    for source in SEARCH_SOURCES:
        state = _state(db, user.id, source)
        due = state.next_run_at is None or aware(state.next_run_at) <= now
        if not (due or force):
            continue
        try:
            summary = _run_source(db, seeker, source, settings, client)
        except feeds.FeedError as exc:
            db.rollback()
            state = _state(db, user.id, source)
            state.last_run_at = now
            state.last_ok = False
            state.last_message = str(exc)[:500]
            state.fail_count += 1
            wait = SEARCH_EVERY / 2 if isinstance(exc, feeds.FeedQuotaError) else None
            state.next_run_at = now + (wait or backoff(state.fail_count))
            db.commit()
            out[source] = {"error": str(exc)}
            continue
        state.last_run_at = now
        if "skipped" in summary:
            state.last_ok = None
            state.last_message = summary["skipped"]
            state.next_run_at = now + timedelta(hours=1)  # pick up a key soon after it's added
        else:
            state.last_ok = True
            state.fail_count = 0
            state.results += summary["results"]
            state.added += summary["added"]
            state.last_message = (
                f"{summary['queries']} searches, {summary['results']} results, "
                f"{summary['added']} new jobs for you."
            )
            state.next_run_at = now + SEARCH_EVERY
        db.commit()
        out[source] = summary
    return out


# --- seed: hiring startups (DISC-10) -------------------------------------------------------


def startup_wanted(seeker: Seeker, s: feeds.Startup) -> bool:
    country = COUNTRY_NAMES.get(seeker.pref.search_country or "", "")
    if country and (country in s.regions or country in s.locations):
        return True
    return remote_wanted(seeker) and "Fully Remote" in s.regions


def seed_startups(db: Session, users: list[User], client: httpx.Client, seekers: Seekers) -> dict:
    """Add hiring startups in each user's regions to the companies explored, weekly."""
    now = now_utc()
    due = []
    for u in users:
        seeker = seekers.get(db, u.id)
        state = _state(db, u.id, "startups")
        if not (seeker.pref.discover_startups and seeker.can_explore):
            continue
        if state.next_run_at is None or aware(state.next_run_at) <= now:
            due.append((seeker, state))
    db.commit()
    if not due:
        return {}
    try:
        listed = feeds.hiring_startups(client)
    except feeds.FeedError as exc:
        for _, state in due:
            state.last_run_at, state.last_ok = now, False
            state.last_message = str(exc)[:500]
            state.fail_count += 1
            state.next_run_at = now + backoff(state.fail_count)
        db.commit()
        return {"error": str(exc)}
    known = set(db.scalars(select(Company.normalized_name)))
    created = 0
    for seeker, state in due:
        mine = [s for s in listed if startup_wanted(seeker, s)]
        new = 0
        for s in mine:
            norm = normalize_company(s.name)
            if not norm or norm in known or created >= MAX_NEW_STARTUPS:
                continue
            known.add(norm)
            db.add(
                Company(
                    name=clip(s.name, 200),
                    normalized_name=norm,
                    careers_url=clip(s.website, 500),
                    found_via="startups",
                )
            )
            new += 1
            created += 1
        state.last_run_at, state.last_ok, state.fail_count = now, True, 0
        state.results += len(mine)
        state.last_message = (
            f"{len(mine)} hiring startups in your regions; {new} new to the app. Their job "
            "boards are looked for a few an hour."
        )
        state.next_run_at = now + STARTUPS_EVERY
        db.commit()
    return {"new_companies": created}


def seed_companies(db: Session, users: list[User], client: httpx.Client, seekers: Seekers) -> dict:
    """Add listed tech companies hiring in each user's country, weekly. Their boards are
    already known, so they're read from the next runs on."""
    now = now_utc()
    due: list[tuple[str, SourceState]] = []
    for u in users:
        seeker = seekers.get(db, u.id)
        state = _state(db, u.id, "companies")
        if not (seeker.pref.discover_startups and seeker.can_explore):
            continue
        if state.next_run_at is None or aware(state.next_run_at) <= now:
            due.append((seeker.pref.search_country, state))
    db.commit()
    if not due:
        return {}
    try:
        hiring = feeds.companies_hiring(client, {c: in_country(c) for c, _ in due})
    except feeds.FeedError as exc:
        for _, state in due:
            state.last_run_at, state.last_ok = now, False
            state.last_message = str(exc)[:500]
            state.fail_count += 1
            state.next_run_at = now + backoff(state.fail_count)
        db.commit()
        return {"error": str(exc)}
    boards = {(c.ats, c.board_token) for c in db.scalars(select(Company)) if c.ats}
    created = 0
    for country, state in due:
        new = 0
        for item in hiring[country]:
            if (item.ref.ats, item.ref.token) in boards:
                continue
            boards.add((item.ref.ats, item.ref.token))
            known = find_company(db, item.name)
            if known and known.ats:
                continue  # its board was found another way
            company = get_company(db, item.name, item.ref.ats, item.ref.token)
            company.found_via = company.found_via or "companies"
            company.ats_checked_at = now
            new += 1
        created += new
        state.last_run_at, state.last_ok, state.fail_count = now, True, 0
        state.results += len(hiring[country])
        state.last_message = (
            f"{len(hiring[country])} companies hiring in your country; {new} new to the app."
        )
        state.next_run_at = now + STARTUPS_EVERY
        db.commit()
    return {"new_companies": created}
