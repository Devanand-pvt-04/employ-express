"""The discovery run: read alert emails, search job sites, find boards, poll watched and
explored companies, fetch JDs.

Cloud Scheduler calls it every hour as the `tick` job (POST /api/jobs/tick). Each run works
until its time budget is spent and leaves the rest for the next one, so a run never outlasts
the request. Each company is polled at most once a day (DISC-2); a failing board backs off.
Proactive discovery (searches, explored boards, the startup list) is in explore.py.
"""

import imaplib
import logging
import time
from collections.abc import Callable
from datetime import timedelta

import httpx
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from app import llm
from app.config import Settings, get_settings
from app.discovery import alerts, ats, explore, jd
from app.discovery.http import Robots, make_client, never_fetch
from app.discovery.store import (
    Seen,
    aware,
    backoff,
    ensure_match,
    get_company,
    now_utc,
    upsert_job,
    watchers,
)
from app.discovery.text import clip
from app.models import (
    Application,
    Company,
    Credential,
    Job,
    JobSource,
    MailCursor,
    Match,
    User,
    Watch,
)
from app.security import EncryptionKeyMissing, decrypt_secret
from app.tracking import inbox as tracking
from app.tracking.classify import by_rules, link

log = logging.getLogger("employexpress.discovery")

POLL_EVERY = timedelta(hours=20)  # "once a day", with slack so an hourly run doesn't drift
FIRST_READ_DAYS = 14  # how far back the first inbox read goes
MAX_EMAILS_PER_RUN = 150
MAX_AI_CALLS_PER_USER = 20
PROBES_PER_RUN = 12
JD_FETCHES_PER_RUN = 40
EXPLORE_POLLS_PER_RUN = 30  # boards nobody watches, read for users who explore (DISC-9)
GONE_CHECKS_PER_POLL = 10  # postings missing from a partly read board, looked up one by one
RECHECK_ATS_AFTER = timedelta(days=30)
# Bump when the email parsers learn to read emails they couldn't before: the next inbox read
# goes back FIRST_READ_DAYS again (once) if any emails were left unread.
PARSER_VERSION = 2  # 2: Naukri /jd/ links, promos, "you applied" and hiring-system emails, forwards


class Budget:
    def __init__(self, seconds: float):
        self.end = time.monotonic() + seconds

    def left(self) -> float:
        return self.end - time.monotonic()

    def spent(self) -> bool:
        return self.left() <= 0


# --- polling ATS boards ---------------------------------------------------------------------


def poll_company(
    db: Session, company: Company, client: httpx.Client, seekers: "explore.Seekers | None" = None
) -> dict:
    """Read one company's board; record new, changed and closed postings. Watchers get every
    posting; users who explore get the ones that fit their target roles (DISC-9). On a board
    nobody watches, postings that fit nobody aren't stored."""
    now = now_utc()
    seekers = seekers or explore.Seekers()
    company.last_polled_at = now
    try:
        raws = ats.fetch_board(
            company.ats or "", company.board_token or "", client, explore.places_wanted(db, seekers)
        )
    except ats.BoardError as exc:
        company.fail_count += 1
        company.poll_ok = False
        company.poll_message = str(exc)
        company.next_poll_at = now + ats_backoff(company.fail_count)
        db.commit()
        return {"ok": False, "error": str(exc)}

    users = watchers(db, company.id)
    stats = {"ok": True, "found": len(raws), "new": 0, "changed": 0, "closed": 0, "explored": 0}
    seen_refs: set[str] = set()
    open_jobs: list[tuple[ats.RawJob, Job]] = []
    sources = list(
        db.scalars(
            select(JobSource).where(
                JobSource.site == company.ats,
                JobSource.source_ref.startswith(f"{company.board_token}:", autoescape=True),
            )
        )
    )
    known = {s.source_ref for s in sources}
    explorers = [] if users else seekers.explorers(db, company.id)
    for raw in raws:
        if not raw.title:
            continue
        ref = f"{company.board_token}:{raw.external_id}"
        seen_refs.add(ref)
        if not users and ref not in known:
            if not explore.wanted_by_anyone(company, raw, explorers):
                continue
        result = upsert_job(
            db,
            company,
            Seen(
                source="ats",
                site=company.ats,
                source_ref=ref,
                url=raw.url,
                title=raw.title,
                location=raw.location,
                work_mode=raw.work_mode,
                jd_text=raw.jd_text,
                posted_at=raw.posted_at,
                partial=raw.partial,
            ),  # fmt: skip
            now,
        )
        stats["new"] += result.created
        stats["changed"] += result.changed
        open_jobs.append((raw, result.job))
        if result.created or result.new_source:
            for user_id in users:
                ensure_match(db, user_id, result.job.id, "watch")
    # Postings that left the board are closed. When only part of the board was read, a missing
    # posting is looked up first, longest unseen first, a few per read.
    whole = getattr(raws, "complete", True)
    checks = 0
    for src in sorted(sources, key=lambda s: aware(s.seen_at)):
        if src.source_ref in seen_refs:
            continue
        job = db.get(Job, src.job_id)
        if job is None or job.closed_at is not None:
            continue
        if not whole:
            if checks >= GONE_CHECKS_PER_POLL:
                break
            checks += 1
            src.seen_at = now
            if not _gone(src, client):
                continue
        job.closed_at = now
        stats["closed"] += 1
    stats["explored"] = explore.match_explorers(db, company, open_jobs, seekers)
    company.poll_ok = True
    company.fail_count = 0
    company.open_jobs = len(seen_refs)
    company.poll_message = f"{len(seen_refs)} open jobs"
    company.next_poll_at = now + POLL_EVERY
    db.commit()
    return stats


def _gone(src: JobSource, client: httpx.Client) -> bool:
    token, job_id = src.source_ref.split(":", 1)
    try:
        return ats.fetch_one(src.site, token, job_id, client) is None
    except ats.BoardError:
        return False  # couldn't tell


def ats_backoff(fail_count: int) -> timedelta:
    return backoff(fail_count)


def due_companies(db: Session, user_id: int | None = None) -> list[Company]:
    now = now_utc()
    watched = select(Watch.company_id)
    if user_id is not None:
        watched = watched.where(Watch.user_id == user_id)
    rows = db.scalars(
        select(Company)
        .where(Company.id.in_(watched), Company.ats.is_not(None))
        .order_by(Company.next_poll_at.is_not(None), Company.next_poll_at)
    )
    return [c for c in rows if c.next_poll_at is None or aware(c.next_poll_at) <= now]


# --- finding boards for companies seen in alerts (DISC-6) -----------------------------------


def board_from_site(website: str, client: httpx.Client, robots: Robots) -> ats.AtsRef | None:
    """A company's ATS board, from links on its home page or its careers page."""
    if not website or never_fetch(website):
        return None
    base = website.rstrip("/")
    if not base.startswith("http"):
        base = "https://" + base
    for url in (base, base + "/careers", base + "/jobs"):
        if not robots.allowed(url):
            continue
        try:
            resp = client.get(url, headers={"Accept": "text/html"})
        except httpx.HTTPError:
            continue
        if resp.status_code != 200:
            continue
        ref = ats.parse_ats_url(str(resp.url)) or ats.find_ats_in_html(resp.text)
        if ref:
            return ats.AtsRef(ref.ats, ref.token)
    return None


def probe_companies(db: Session, client: httpx.Client, budget: Budget, limit: int) -> int:
    """Look for supported boards of companies seen in alert emails or search results, and of
    startups from the startup list (DISC-6, DISC-10)."""
    cutoff = now_utc() - RECHECK_ATS_AFTER
    seen_in_alerts = exists().where(
        JobSource.source.in_(("alert_email", "search")),
        JobSource.job_id == Job.id,
        Job.company_id == Company.id,
    )
    found_by_app = Company.found_via == "startups"
    rows = list(
        db.scalars(
            select(Company)
            .where(
                Company.ats.is_(None),
                or_(Company.ats_checked_at.is_(None), Company.ats_checked_at < cutoff),
                or_(seen_in_alerts, found_by_app),
            )
            .order_by(Company.ats_checked_at.is_not(None), Company.id.desc())
            .limit(limit)
        )
    )
    found = 0
    robots = Robots(client)
    for company in rows:
        if budget.spent():
            break
        company.ats_checked_at = now_utc()
        ref = board_from_site(company.careers_url, client, robots) or ats.probe_board(
            company.name, client
        )
        if ref:
            taken = db.scalar(
                select(Company).where(Company.ats == ref.ats, Company.board_token == ref.token)
            )
            if taken is None:
                company.ats, company.board_token = ref.ats, ref.token
                found += 1
        db.commit()
    return found


# --- alert emails (DISC-3) -------------------------------------------------------------------


def _imap_login(cred: Credential, settings: Settings) -> imaplib.IMAP4_SSL:
    conf = cred.settings or {}
    secret = decrypt_secret(cred.secret_encrypted or "", settings)
    conn = imaplib.IMAP4_SSL(
        conf.get("host") or "imap.gmail.com",
        int(conf.get("port") or 993),
        timeout=settings.connection_timeout * 3,
    )
    conn.login(conf.get("username") or "", secret)
    return conn


def _ai_for(db: Session, user: User, settings: Settings) -> Callable | None:
    conf = llm.config_for(db, user, settings)
    if conf is None:
        return None
    calls = {"n": 0}

    def ask(system: str, prompt: str) -> dict:
        if calls["n"] >= MAX_AI_CALLS_PER_USER:
            raise llm.LLMError("AI call limit for this run reached")
        if not llm.background_ok(conf):
            raise llm.LLMError("Keeping the rest of today's AI requests for you")
        calls["n"] += 1
        return llm.chat_json(conf, system, prompt, timeout=settings.llm_timeout)

    return ask


def save_alert(db: Session, user: User, alert: alerts.ParsedAlert) -> int:
    """Store an alert's jobs for the user. Returns how many were new to the user."""
    added = 0
    for item in alert.jobs:
        if not item.complete:
            continue
        _, created = _save_alert_job(db, user, item)
        added += created
    return added


def _save_alert_job(db: Session, user: User, item: alerts.AlertJob, status: str = "new"):
    """One job from an email, in the user's inbox: (job, new to the user)."""
    ref = ats.parse_ats_url(item.url) if item.site in jd.ATS_SITES else None
    company = get_company(db, item.company, ref.ats if ref else None, ref.token if ref else None)
    result = upsert_job(
        db,
        company,
        Seen(
            source="alert_email",
            site=item.site,
            source_ref=item.external_id,
            url=item.url,
            title=item.title,
            location=item.location,
            work_mode=item.work_mode,
            jd_text=item.snippet,
            user_id=user.id,
            partial=True,
        ),  # fmt: skip
    )
    match, created = ensure_match(db, user.id, result.job.id, "alert_email", status=status)
    if status == "saved" and match.status in ("new", "shown"):
        match.status = "saved"
    return result.job, created


def _known_jobs(db: Session, alert: alerts.ParsedAlert) -> list[int]:
    """Jobs the app already has for an email's job links (the same posting on the same site)."""
    ids: list[int] = []
    for item in alert.jobs:
        job_id = db.scalar(
            select(JobSource.job_id).where(
                JobSource.site == item.site, JobSource.source_ref == item.external_id
            )
        )
        if job_id is not None and job_id not in ids:
            ids.append(job_id)
    return ids


def _hiring_email(
    db: Session, user: User, raw: bytes, alert: alerts.ParsedAlert, ask, own
) -> bool | None:
    """An email from one company's hiring system (Workable, Greenhouse, ...) that links its job
    posting: a confirmation or update about an application (TRK-2). The job link ties it to
    the exact application when the app already knows the job. Returns whether it was tracked,
    or None when it isn't about an application (a talent-community newsletter is an alert)."""
    try:
        mail = tracking.parse(raw)
        kind, _ = by_rules(mail)
        if kind == "other" or (own and mail.sender in own):
            return None
        job_ids = _known_jobs(db, alert)
        app_id = None
        if job_ids:
            app_id = db.scalar(
                select(Application.id).where(
                    Application.user_id == user.id, Application.job_id.in_(job_ids)
                )
            )
        if app_id is None:
            # The job may have come from another source: link by company and role instead.
            app_id, sure, _ = link(mail, tracking.targets(db, user.id))
            if not sure:
                app_id = None
        if app_id is None and kind == "received":
            # Applied outside the app: track it from this confirmation.
            if not job_ids:
                job_ids = [
                    _save_alert_job(db, user, item, status="saved")[0].id
                    for item in alerts.for_hiring_email(alert, mail.subject)
                ]
            return tracking.applied_on_site(db, user, raw, job_ids) is not None
        return tracking.handle(db, user, raw, ask, skip_from=own, app_hint=app_id) is not None
    except Exception:  # noqa: BLE001  one odd email never stops the inbox read
        db.rollback()
        log.exception("Reading a hiring email failed for user %s", user.id)
        return False  # still not a job alert


def applied_on_site(db: Session, user: User, raw: bytes, alert: alerts.ParsedAlert, ask) -> bool:
    """A job site's "you applied" email: its jobs go to the application tracker (TRK-2)."""
    try:
        if ask and any(not j.complete for j in alert.jobs):
            try:
                alerts.fill_with_ai(alert, ask)
            except llm.LLMError as exc:
                log.info("AI couldn't read an application email: %s", exc)
        job_ids = [
            _save_alert_job(db, user, item, status="saved")[0].id
            for item in alert.jobs
            if item.complete
        ]
        return tracking.applied_on_site(db, user, raw, job_ids) is not None
    except Exception:  # noqa: BLE001  one odd email never stops the inbox read
        db.rollback()
        log.exception("Reading an application confirmation failed for user %s", user.id)
        return False


def read_inbox(
    db: Session, user: User, settings: Settings, budget: Budget, use_ai: bool = True
) -> dict:
    """Read new alert emails in the user's job inbox, read-only (messages stay unread)."""
    cred = db.scalar(
        select(Credential).where(Credential.user_id == user.id, Credential.kind == "imap")
    )
    if cred is None or not cred.secret_encrypted or not (cred.settings or {}).get("username"):
        return {"skipped": "job inbox not set up"}
    cursor = db.get(MailCursor, user.id) or MailCursor(user_id=user.id, last_uid=0, unparsed=[])
    db.add(cursor)
    cursor.last_run_at = now_utc()
    if (cursor.parser_version or 0) < PARSER_VERSION:
        if cursor.unparsed:
            cursor.last_uid = 0  # re-read recent mail: reading it again changes nothing else
        cursor.unparsed = []
        cursor.parser_version = PARSER_VERSION
    stats = {"emails": 0, "alerts": 0, "jobs": 0, "unparsed": 0, "tracked": 0}
    try:
        conn = _imap_login(cred, settings)
    except (OSError, imaplib.IMAP4.error, EncryptionKeyMissing) as exc:
        cursor.last_ok = False
        cursor.last_message = f"Couldn't sign in to the job inbox: {exc}"[:500]
        db.commit()
        return {"error": cursor.last_message}
    ask = _ai_for(db, user, settings) if use_ai else None
    # Emails that aren't alerts may be replies about applications (TRK-2).
    apps = tracking.targets(db, user.id)
    own = tracking.own_address(db, user.id)
    try:
        status, _ = conn.select("INBOX", readonly=True)
        if status != "OK":
            raise imaplib.IMAP4.error("couldn't open INBOX")
        validity = int((conn.response("UIDVALIDITY")[1] or [b"0"])[0] or 0)
        if cursor.uidvalidity != validity or not cursor.last_uid:
            since = (now_utc() - timedelta(days=FIRST_READ_DAYS)).strftime("%d-%b-%Y")
            _, data = conn.uid("SEARCH", None, f"SINCE {since}")
            cursor.uidvalidity, cursor.last_uid = validity, 0
        else:
            _, data = conn.uid("SEARCH", None, f"UID {cursor.last_uid + 1}:*")
        uids = sorted(int(u) for u in (data[0] or b"").split() if int(u) > cursor.last_uid)
        for uid in uids[:MAX_EMAILS_PER_RUN]:
            if budget.spent():
                break
            _, parts = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
            raw = next((p[1] for p in parts or [] if isinstance(p, tuple)), None)
            cursor.last_uid = uid
            stats["emails"] += 1
            if not raw:
                continue
            alert = alerts.parse_alert(raw)
            hiring = (
                _hiring_email(db, user, raw, alert, ask, own)
                if alerts.from_hiring_system(alert)
                else None
            )
            if hiring is not None:
                # "Thanks for applying to Weekday AI" from Workable links its job, but it is
                # about an application, not a job alert.
                stats["tracked"] += hiring
                db.commit()
                continue
            if alerts.is_apply_confirmation(alert):
                # "You applied for 1 job": the tracker's, not new jobs for the inbox.
                if applied_on_site(db, user, raw, alert, ask):
                    stats["tracked"] += 1
                db.commit()
                continue
            if alert.site is None:
                if apps and _track(db, user, raw, ask, apps, own):
                    stats["tracked"] += 1
                    db.commit()
                    continue
                # Safety notices, tips and offers from job sites are skipped quietly.
                if alerts.looks_like_alert(alert):
                    _note_unparsed(cursor, alert)
                    stats["unparsed"] += 1
                db.commit()
                continue
            stats["alerts"] += 1
            if ask and any(not j.complete for j in alert.jobs):
                try:
                    alerts.fill_with_ai(alert, ask)
                except llm.LLMError as exc:
                    log.info("AI couldn't read an alert: %s", exc)
                    ask = None  # out of quota or broken: don't retry for every email
            if not any(j.complete for j in alert.jobs):
                _note_unparsed(cursor, alert)
                stats["unparsed"] += 1
            stats["jobs"] += save_alert(db, user, alert)
            db.commit()
        cursor.last_ok = True
        left = max(len(uids) - stats["emails"], 0)
        cursor.last_message = (
            f"Read {stats['emails']} new emails: {stats['alerts']} job alerts, "
            f"{stats['jobs']} new jobs"
            + (f", {stats['tracked']} about applications." if stats["tracked"] else ".")
            + (f" {left} more next time." if left else "")
        )
    except (OSError, imaplib.IMAP4.error) as exc:
        cursor.last_ok = False
        cursor.last_message = f"Reading the job inbox failed: {exc}"[:500]
        stats["error"] = cursor.last_message
    finally:
        cursor.emails_read += stats["emails"]
        cursor.alerts_parsed += stats["alerts"]
        cursor.jobs_found += stats["jobs"]
        db.commit()
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass
    return stats


def _track(db: Session, user: User, raw: bytes, ask, apps, own) -> bool:
    try:
        return tracking.handle(db, user, raw, ask, apps, own) is not None
    except Exception:  # noqa: BLE001  one odd email never stops the inbox read
        db.rollback()
        log.exception("Reading an application email failed for user %s", user.id)
        return False


def _note_unparsed(cursor: MailCursor, alert: alerts.ParsedAlert) -> None:
    entry = {"subject": clip(alert.subject, 150), "from": alert.sender, "at": now_utc().isoformat()}
    cursor.unparsed = ([entry] + list(cursor.unparsed or []))[:20]


# --- full descriptions (DISC-4) -------------------------------------------------------------


def fill_jds(
    db: Session, client: httpx.Client, robots: Robots, budget: Budget, limit: int,
    user_id: int | None = None,
) -> int:  # fmt: skip
    wanted = select(Match.job_id).where(Match.status != "dismissed")
    if user_id is not None:
        wanted = wanted.where(Match.user_id == user_id)
    jobs = list(
        db.scalars(
            select(Job)
            .where(
                Job.partial.is_(True),
                Job.closed_at.is_(None),
                Job.jd_fetch_attempts < jd.MAX_ATTEMPTS,
                Job.id.in_(wanted),
            )
            .order_by(Job.jd_fetch_attempts, Job.id.desc())
            .limit(limit)
        )
    )
    filled = 0
    for job in jobs:
        if budget.spent():
            break
        try:
            filled += jd.fill_jd(db, job, client, robots)
        except Exception:  # noqa: BLE001  one bad page never stops the run
            log.exception("JD fetch failed for job %s", job.id)
        db.commit()
    return filled


# --- the run --------------------------------------------------------------------------------


def run(
    db: Session, settings: Settings, budget_s: float, user: User | None = None,
    client: httpx.Client | None = None,
) -> dict:  # fmt: skip
    """One discovery pass, for every user (the hourly job) or just one (the Check now button)."""
    budget = Budget(budget_s)
    own = client is None
    client = client or make_client()
    summary: dict = {
        "inbox": {}, "searches": {}, "startups": {}, "companies": {}, "boards_found": 0,
        "polled": {}, "explored": {}, "jds_filled": 0, "errors": [],
    }  # fmt: skip
    seekers = explore.Seekers()
    try:
        users = [user] if user else list(db.scalars(select(User)))
        for u in users:
            if budget.spent():
                break
            try:
                summary["inbox"][u.id] = read_inbox(db, u, settings, budget)
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                log.exception("Inbox read failed for user %s", u.id)
                summary["errors"].append(f"inbox {u.id}: {exc}")
        for u in users:
            if budget.left() < 60:
                break
            try:
                summary["searches"][u.id] = explore.run_searches(db, u, settings, client, seekers)
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                log.exception("Job-site searches failed for user %s", u.id)
                summary["errors"].append(f"search {u.id}: {exc}")
        if user is None:
            try:
                summary["startups"] = explore.seed_startups(db, users, client, seekers)
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                log.exception("Startup list failed")
                summary["errors"].append(f"startups: {exc}")
            try:
                summary["companies"] = explore.seed_companies(db, users, client, seekers)
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                log.exception("Company list failed")
                summary["errors"].append(f"companies: {exc}")
        try:
            summary["boards_found"] = probe_companies(db, client, budget, PROBES_PER_RUN)
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log.exception("Board probing failed")
            summary["errors"].append(f"probe: {exc}")
        for company in due_companies(db, user.id if user else None):
            if budget.left() < 15:
                break
            try:
                summary["polled"][company.name] = poll_company(db, company, client, seekers)
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                log.exception("Polling %s failed", company.name)
                summary["errors"].append(f"poll {company.name}: {exc}")
        # Boards nobody watches, for users who explore. Only in the hourly run: Check now
        # stays quick.
        if user is None and explore.anyone_explores(db):
            for company in explore.explore_due(db, EXPLORE_POLLS_PER_RUN):
                if budget.left() < 120:  # leave time for descriptions
                    break
                try:
                    summary["explored"][company.name] = poll_company(db, company, client, seekers)
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    log.exception("Exploring %s failed", company.name)
                    summary["errors"].append(f"explore {company.name}: {exc}")
        try:
            summary["jds_filled"] = fill_jds(
                db, client, Robots(client), budget, JD_FETCHES_PER_RUN, user.id if user else None
            )
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log.exception("JD fetching failed")
            summary["errors"].append(f"jd: {exc}")
    finally:
        if own:
            client.close()
    return summary


def tick() -> dict:
    """The discovery part of the hourly scheduled job (see app/tick.py)."""
    from app.db import SessionLocal

    settings = get_settings()
    with SessionLocal() as db:
        result = run(db, settings, settings.discovery_budget_seconds)
    polled = result["polled"]
    explored = result["explored"]
    both = list(polled.values()) + list(explored.values())
    searched = [s for per in result["searches"].values() for s in per.values()]
    return {
        "status": "ok",
        "emails_read": sum(v.get("emails", 0) for v in result["inbox"].values()),
        "alert_jobs": sum(v.get("jobs", 0) for v in result["inbox"].values()),
        "search_jobs": sum(s.get("added", 0) for s in searched),
        "companies_polled": len(polled),
        "companies_explored": len(explored),
        "explore_jobs": sum(v.get("explored", 0) for v in both),
        "startups_added": result["startups"].get("new_companies", 0),
        "companies_added": result["companies"].get("new_companies", 0),
        "new_jobs": sum(v.get("new", 0) for v in both),
        "closed_jobs": sum(v.get("closed", 0) for v in both),
        "boards_found": result["boards_found"],
        "jds_filled": result["jds_filled"],
        "errors": result["errors"][:10],
    }
