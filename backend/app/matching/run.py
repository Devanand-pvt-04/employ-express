"""Scoring every user's inbox, and reading new job descriptions with the AI model.

Runs in the hourly `tick` after discovery, and for one user from Check now. In order:
1. Score every job whose inputs changed since its last score (or the user's preferences or
   skills changed) from keywords, or from the AI's reading where there is one. No AI calls.
2. The keyword prefilter: the best-scoring jobs not ruled out by a hard filter, whose
   description hasn't been read, go to the AI model, a few per run (Groq's free limits).
3. Score those again from what the AI read.
"""

import logging
import time
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import llm
from app.config import Settings
from app.discovery.run import Budget
from app.discovery.store import now_utc
from app.matching import parse
from app.matching.score import Profile, load_profile, score_job
from app.models import Company, Job, Match, MatchState, Preference, User

log = logging.getLogger("employexpress.matching")

PREFILTER_MIN = 15  # keyword score (50 at most) a job needs before the AI reads it
BATCH = 200
MAX_WAIT_S = 20  # longest wait for Groq's per-minute limit before giving up for this run


def ensure_state(db: Session, user_id: int, profile: Profile) -> MatchState:
    state = db.get(MatchState, user_id)
    if state is None:
        state = MatchState(user_id=user_id, profile_sig="", digest_date="", digest_message="")
        db.add(state)
    sig = profile.signature()
    if state.profile_sig != sig:
        state.profile_sig = sig
        state.profile_changed_at = now_utc()
    db.flush()
    return state


def _stale(db: Session, user_id: int, since: datetime | None, limit: int):
    conds = [Match.scored_at.is_(None), Match.scored_at < Job.match_inputs_at]
    if since is not None:
        conds.append(Match.scored_at < since)
    return db.execute(
        select(Match, Job, Company)
        .join(Job, Job.id == Match.job_id)
        .join(Company, Company.id == Job.company_id)
        .where(
            Match.user_id == user_id,
            Match.status != "dismissed",
            Job.closed_at.is_(None),
            or_(*conds),
        )
        .order_by(Match.id.desc())
        .limit(limit)
    ).all()


def score_user(db: Session, user_id: int, budget: Budget | None = None) -> int:
    """Score the user's jobs that need it. Returns how many were scored."""
    profile = load_profile(db, user_id)
    state = ensure_state(db, user_id, profile)
    db.commit()
    done: set[int] = set()
    while budget is None or not budget.spent():
        rows = _stale(db, user_id, state.profile_changed_at, BATCH)
        rows = [r for r in rows if r[0].id not in done]
        if not rows:
            break
        now = now_utc()
        for match, job, company in rows:
            result = score_job(profile, job, company)
            match.score = result.score
            match.reasons = result.reasons
            match.filtered = result.filtered
            match.score_source = result.source
            match.checked = result.checked
            match.bonus = result.bonus
            match.scored_at = now
            done.add(match.id)
        state.last_scored_at = now
        db.commit()
    return len(done)


def _to_read(db: Session, user_id: int, limit: int = 40) -> list[tuple[Job, Company]]:
    """The user's best keyword-scored jobs whose full description the AI hasn't read."""
    pref = db.get(Preference, user_id)
    floor = min(PREFILTER_MIN, pref.score_threshold if pref else PREFILTER_MIN)
    rows = db.execute(
        select(Job, Company)
        .join(Match, Match.job_id == Job.id)
        .join(Company, Company.id == Job.company_id)
        .where(
            Match.user_id == user_id,
            Match.status != "dismissed",
            Match.filtered.is_(False),
            Match.score >= floor,
            Job.closed_at.is_(None),
            Job.partial.is_(False),
        )
        # Unread first: read jobs, which score higher, would otherwise fill the whole page.
        .order_by(Match.score_source == "ai", Match.score.desc(), Job.first_seen.desc())
        .limit(limit * 4)
    ).all()
    return [(j, c) for j, c in rows if parse.needs_parse(j)][:limit]


def asker(conf: llm.LLMConfig, settings: Settings):
    def ask(system: str, prompt: str) -> dict:
        return llm.chat_json(conf, system, prompt, timeout=min(settings.llm_timeout, 60))

    return ask


def read_jobs(
    db: Session,
    users: list[User],
    settings: Settings,
    budget: Budget,
    per_key: int,
) -> dict:
    """Have the AI read the most promising new descriptions, at most per_key per API key."""
    used: dict[str, int] = {}
    blocked: set[str] = set()
    stats = {"read": 0, "errors": []}
    for user in users:
        conf = llm.config_for(db, user, settings)
        if conf is None:
            continue
        key = conf.api_key
        ask = asker(conf, settings)
        for job, company in _to_read(db, user.id):
            if key in blocked or used.get(key, 0) >= per_key or budget.left() < 30:
                break
            if not parse.needs_parse(job):  # read for another user already
                continue
            if not llm.background_ok(conf):
                break  # leave the rest of today's requests to the user
            used[key] = used.get(key, 0) + 1
            try:
                try:
                    parse.parse_job(job, company.name, ask)
                except llm.RateLimited as exc:
                    wait = exc.retry_after
                    if wait is None or wait > MAX_WAIT_S or budget.left() < wait + 40:
                        raise
                    time.sleep(wait)
                    parse.parse_job(job, company.name, ask)
                db.commit()
                stats["read"] += 1
            except llm.LLMError as exc:
                db.rollback()
                blocked.add(key)  # out of quota or broken: try again next run
                stats["errors"].append(f"AI reading for user {user.id}: {exc}")
                log.info("Stopped AI reading for user %s: %s", user.id, exc)
    return stats


def run(
    db: Session,
    settings: Settings,
    budget_s: float,
    user: User | None = None,
    ai_per_key: int | None = None,
) -> dict:
    """Score everyone's inbox (or one user's) and read the best new descriptions."""
    budget = Budget(budget_s)
    users = [user] if user else list(db.scalars(select(User)))
    summary: dict = {"scored": 0, "ai_read": 0, "errors": []}
    for u in users:
        try:
            summary["scored"] += score_user(db, u.id, budget)
        except Exception as exc:  # noqa: BLE001  one user's failure never stops the others
            db.rollback()
            log.exception("Scoring failed for user %s", u.id)
            summary["errors"].append(f"score {u.id}: {exc}")
    per_key = settings.match_ai_per_run if ai_per_key is None else ai_per_key
    if per_key > 0 and not budget.spent():
        try:
            stats = read_jobs(db, users, settings, budget, per_key)
            summary["ai_read"] = stats["read"]
            summary["errors"] += stats["errors"]
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log.exception("AI reading failed")
            summary["errors"].append(f"ai: {exc}")
        if summary["ai_read"]:
            for u in users:
                try:
                    score_user(db, u.id, budget)
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    summary["errors"].append(f"score {u.id}: {exc}")
    return summary
