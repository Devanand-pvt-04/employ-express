"""The LinkedIn profile coach (COACH-2 to COACH-6).

Plain code compares the uploaded profile with the fact bank, the master resume's header, the
user's target roles and the skills that keep coming up in the jobs they saved. Every suggested
edit is built from facts and names the facts it came from; the About text may be polished by the
AI model, and goes through the same check as tailored bullets (only the facts' numbers and
skills).
"""

import re
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import tailor
from app.discovery.store import now_utc
from app.discovery.text import fold, normalize_company, normalize_title
from app.matching import skills as sk
from app.models import Document, Fact, Job, Match, Preference, ResumeContact, User
from app.resume_pdf import date_range
from app.schemas import CoachEdit, CoachIssue, JdSkill, LinkedInPosition, LinkedInProfile

KIND = "linkedin_audit"
WINDOW_DAYS = 30
REMIND_EVERY = timedelta(days=30)
REMIND_GAP = timedelta(days=7)  # at most one reminder a week
HEADLINE_MAX = 220
ABOUT_MIN = 300
TOP_N = 15


def _n(n: int, word: str, plural: str = "s") -> str:
    return f"{n} {word}" + ("" if n == 1 else plural)


# --- skills in the user's saved jobs (COACH-3) --------------------------------------------------


def jd_skills(db: Session, user: User, pref: Preference | None, now: datetime | None = None):
    """The skills most often asked for in the jobs the user saved in the last 30 days, as
    [(canonical, shown, count)], with a note on which jobs were counted. With few saved jobs,
    the best matches of the period are counted too."""
    since = (now or now_utc()) - timedelta(days=WINDOW_DAYS)
    base = (
        select(Job)
        .join(Match, Match.job_id == Job.id)
        .where(Match.user_id == user.id, Match.updated_at >= since)
    )
    jobs = list(db.scalars(base.where(Match.status == "saved")))
    basis = f"the {_n(len(jobs), 'job')} you saved in the last {WINDOW_DAYS} days"
    if len(jobs) < 5:
        threshold = pref.score_threshold if pref else 60
        more = db.scalars(
            base.where(
                Match.status.in_(("new", "shown")),
                Match.filtered.is_(False),
                Match.checked,
                Match.score >= threshold,
            )
            .order_by(Match.score.desc())
            .limit(50)
        )
        seen = {j.id for j in jobs}
        extra = [j for j in more if j.id not in seen]
        jobs += extra
        saved = len(jobs) - len(extra)
        basis = (
            f"the {_n(saved, 'job')} you saved and your {_n(len(extra), 'best match', 'es')} "
            f"(scoring {threshold}+) in the last {WINDOW_DAYS} days"
            if extra
            else f"the {_n(saved, 'job')} you saved in the last {WINDOW_DAYS} days"
        )
    counts: Counter[str] = Counter()
    shown: dict[str, str] = {}
    vocab = {c: c for c in sk.VOCABULARY}
    for job in jobs:
        parsed = job.jd_parsed if job.jd_parsed and not job.partial else None
        if parsed:
            names = (parsed.get("required_skills") or []) + (
                parsed.get("nice_to_have_skills") or []
            )
        else:
            names = sk.find_in_text(vocab, f"{job.title}\n{job.jd_text or ''}")
        for c in {sk.canon(n): n for n in names if sk.canon(n)}.items():
            counts[c[0]] += 1
            shown.setdefault(c[0], c[1])
    top = [(c, shown[c], n) for c, n in counts.most_common(TOP_N)]
    return top, basis, len(jobs)


# --- the audit (COACH-2, COACH-4, COACH-5) -----------------------------------------------------


def _norm_title(t: str) -> str:
    return normalize_title(t or "")


def _words(t: str) -> set[str]:
    return set(re.findall(r"[a-z0-9+#]+", fold(t or "")))


def _same_company(a: str, b: str) -> bool:
    x, y = normalize_company(a or ""), normalize_company(b or "")
    return bool(x and y) and (x == y or x in y or y in x)


def _month(v: str) -> str:
    return v[:7] if len(v) >= 7 else v


def _pos_dates(p: LinkedInPosition) -> str:
    return date_range(Fact(start=p.start, end=p.end, current=p.current))


def _match_roles(roles: list[Fact], positions: list[LinkedInPosition]):
    """Pairs of (fact role, LinkedIn position or None), and positions with no fact."""
    left = list(range(len(positions)))
    pairs: list[tuple[Fact, LinkedInPosition | None]] = []
    for f in roles:
        best = None
        for i in left:
            p = positions[i]
            if _same_company(f.org, p.company) and (
                _norm_title(f.title) == _norm_title(p.title)
                or (f.start and p.start and f.start[:4] == p.start[:4])
            ):
                best = i
                break
        if best is None:  # same company, any title
            best = next((i for i in left if _same_company(f.org, positions[i].company)), None)
        if best is not None:
            left.remove(best)
        pairs.append((f, positions[best] if best is not None else None))
    return pairs, [positions[i] for i in left]


def _bullets(bank: tailor.Bank, f: Fact) -> list[Fact]:
    return [c for c in bank.children.get(f.id, []) if (c.text or c.title)]


def _description(bank: tailor.Bank, f: Fact) -> str:
    lines = [f.text] if f.text else []
    lines += [f"• {c.text or c.title}" for c in _bullets(bank, f)]
    if f.tags:
        lines.append("Skills: " + ", ".join(f.tags))
    return "\n".join(lines)


def _skill_facts(bank: tailor.Bank, names: list[str]) -> list[int]:
    ids: list[int] = []
    for n in names:
        ids += tailor.evidence(bank, sk.canon(n))[:2]
    return list(dict.fromkeys(ids))


def _ranked_skills(bank: tailor.Bank, jd: list[tuple[str, str, int]], pref: Preference | None):
    """The user's own skills, most asked-for first: JD frequency, then target stacks."""
    have = bank.skills
    out: list[str] = []
    for c, _shown, _n in jd:
        hit = c if c in have else next((h for h in have if sk.covers(c, {h: have[h]})), None)
        if hit and have[hit] not in out:
            out.append(have[hit])
    for s in (pref.stacks if pref else []) or []:
        c = sk.canon(s)
        if c in have and have[c] not in out:
            out.append(have[c])
    for shown in have.values():
        if shown not in out:
            out.append(shown)
    return out


def _target_roles(pref: Preference | None) -> list[str]:
    return [
        r.get("title", "").strip() for r in (pref.roles if pref else []) or [] if r.get("title")
    ]


def _headline(current: Fact | None, targets: list[str], skills: list[str]) -> str:
    """Current title and company, top skills, and the target role, within LinkedIn's limit."""
    lead = (current.title + (f" at {current.org}" if current.org else "")) if current else ""
    tail = ""
    if targets and not (current and _words(targets[0]) <= _words(current.title)):
        tail = f"Open to {targets[0]} roles"
    for n in range(min(4, len(skills)), -1, -1):
        text = " | ".join(p for p in (lead, " · ".join(skills[:n]), tail) if p)
        if len(text) <= HEADLINE_MAX:
            return text
    return lead[:HEADLINE_MAX]


def _about_template(
    bank: tailor.Bank, contact: ResumeContact | None, roles: list[Fact], skills: list[str]
) -> tuple[str, list[int]]:
    """An About section built only from facts: the summary, the strongest bullets (with
    numbers first), and the main skills."""
    ids: list[int] = []
    parts: list[str] = []
    if contact and contact.summary:
        parts.append(contact.summary)
    elif roles:
        r = roles[0]
        parts.append(f"{r.title} at {r.org}." if r.org else f"{r.title}.")
        ids.append(r.id)
    bullets = [c for r in roles for c in _bullets(bank, r)]
    bullets += [c for f in bank.top() if f.kind == "project" for c in _bullets(bank, f)]
    bullets.sort(key=lambda c: (not c.metrics, not any(ch.isdigit() for ch in c.text)))
    picked = bullets[:4]
    if picked:
        parts.append(
            "Some of what I've done:\n" + "\n".join(f"• {c.text or c.title}" for c in picked)
        )
        ids += [c.id for c in picked] + [c.parent_id for c in picked if c.parent_id]
    if skills:
        parts.append("Skills: " + ", ".join(skills[:10]))
        ids += _skill_facts(bank, skills[:10])
    return "\n\n".join(parts), list(dict.fromkeys(ids))


ABOUT_SYSTEM = """You write the About section of a LinkedIn profile from a person's facts.
First person, warm and specific, 120 to 220 words, short paragraphs, may end with a short
list of skills. Use ONLY the facts given: never add numbers, skills, tools, employers or results
that aren't in them. Keep every number exactly as written.
Answer with JSON only: {"about": ""}"""


def _about_ai(ask, draft: str, ids: list[int], bank: tailor.Bank, contact, targets) -> str:
    """The AI's polish of the template, or '' when it fails the truth check."""
    from app.llm import LLMError

    prompt = "Target roles: " + (", ".join(targets) or "not given") + "\n\nFacts:\n" + draft
    try:
        answer = ask(ABOUT_SYSTEM, prompt)
    except LLMError:
        return ""
    text = str(answer.get("about") or "").strip()
    if not text or len(text) > 2600:
        return ""
    if tailor.untraced(text, draft + "\n" + bank.sources_text(ids, contact), bank.vocabulary):
        return ""
    return text


def audit(
    profile: LinkedInProfile,
    bank: tailor.Bank,
    contact: ResumeContact | None,
    pref: Preference | None,
    jd: list[tuple[str, str, int]],
    ask: Callable[[str, str], dict] | None = None,
) -> tuple[list[CoachEdit], list[CoachIssue]]:
    edits: list[CoachEdit] = []
    issues: list[CoachIssue] = []
    roles = [f for f in bank.top(in_resume=False) if f.kind == "role"]
    roles.sort(key=lambda f: (f.current, f.end or f.start, f.start), reverse=True)
    current = next((f for f in roles if f.current), roles[0] if roles else None)
    targets = _target_roles(pref)
    skills = _ranked_skills(bank, jd, pref)

    # Headline: target role and top skills (COACH-2)
    head_words = _words(profile.headline)
    has_target = not targets or any(_words(t) <= head_words for t in targets if _words(t))
    skills_in = [s for s in skills[:8] if sk.in_text(sk.canon(s), profile.headline)]
    if not profile.headline or not has_target or len(skills_in) < 2:
        why = []
        if not profile.headline:
            why.append("The headline is empty.")
        cur = next((p for p in profile.positions if p.current), None)
        if (
            targets
            and not has_target
            and cur
            and not any(_words(t) & _words(cur.title) - {"engineer", "developer"} for t in targets)
        ):
            why.append(
                f"Your current title ({cur.title}) doesn't use the words of your target roles, "
                "and the title should stay true, so the headline has to carry the role."
            )
        elif targets and not has_target:
            why.append(
                f"It doesn't name a role you're after ({', '.join(targets[:3])}); "
                "recruiters search by title."
            )
        if len(skills_in) < 2:
            why.append("Name two to four of your skills that your saved jobs ask for most.")
        ids = ([current.id] if current else []) + _skill_facts(bank, skills[:4])
        edits.append(
            CoachEdit(
                id="headline",
                section="Headline",
                title="Rewrite your headline",
                current=profile.headline,
                suggested=_headline(current, targets, skills),
                why=" ".join(why),
                fact_ids=ids,
            )
        )

    # About: present, long enough, with numbers (COACH-2)
    about = profile.about.strip()
    has_numbers = any(ch.isdigit() for ch in about)
    if len(about) < ABOUT_MIN or not has_numbers:
        draft, ids = _about_template(bank, contact, roles, skills)
        polished = _about_ai(ask, draft, ids, bank, contact, targets) if ask and draft else ""
        why = (
            "Your About section is empty."
            if not about
            else "Your About section is short."
            if len(about) < ABOUT_MIN
            else "Your About section has no numbers; results with numbers stand out."
        )
        if draft:
            edits.append(
                CoachEdit(
                    id="about", section="About", title="Rewrite your About section",
                    current=about, suggested=polished or draft, why=why, fact_ids=ids,
                )
            )  # fmt: skip

    # Experience: missing, stale and empty positions (COACH-2, COACH-5)
    pairs, extra = _match_roles(roles, profile.positions)
    for f, p in pairs:
        if p is None:
            edits.append(
                CoachEdit(
                    id=f"role-{f.id}", section="Experience",
                    title=f"Add {f.title} at {f.org}" if f.org else f"Add {f.title}",
                    suggested=(
                        f"Title: {f.title}\nCompany: {f.org}\nDates: {date_range(f)}"
                        + (f"\nLocation: {f.location}" if f.location else "")
                        + (f"\n\n{_description(bank, f)}" if _bullets(bank, f) or f.text else "")
                    ),
                    why="This role is in your fact bank but not on LinkedIn.",
                    fact_ids=[f.id] + [c.id for c in _bullets(bank, f)],
                )
            )  # fmt: skip
            continue
        if _norm_title(f.title) != _norm_title(p.title):
            issues.append(
                CoachIssue(
                    id=f"title-{f.id}", area="title",
                    text=f"Your title at {f.org or p.company} differs.",
                    linkedin=p.title, fact_bank=f.title, fact_ids=[f.id],
                )
            )  # fmt: skip
        fact_end = "" if f.current else _month(f.end)
        li_end = "" if p.current else _month(p.end)
        if (f.start and p.start and _month(f.start) != _month(p.start)) or (
            fact_end != li_end and (f.current or p.current or (fact_end and li_end))
        ):
            issues.append(
                CoachIssue(
                    id=f"dates-{f.id}", area="dates",
                    text=f"The dates of {f.title} at {f.org or p.company} differ.",
                    linkedin=_pos_dates(p), fact_bank=date_range(f), fact_ids=[f.id],
                )
            )  # fmt: skip
        if len(p.description.strip()) < 80 and _bullets(bank, f):
            edits.append(
                CoachEdit(
                    id=f"desc-{f.id}", section="Experience",
                    title=f"Describe {f.title} at {f.org or p.company}",
                    current=p.description, suggested=_description(bank, f),
                    why="This position has little or no description. Your fact bank has "
                    "bullets for it.",
                    fact_ids=[f.id] + [c.id for c in _bullets(bank, f)],
                )
            )  # fmt: skip
    if current is not None and not any(p.current for p in profile.positions) and profile.positions:
        issues.append(
            CoachIssue(
                id="no-current", area="dates",
                text="LinkedIn shows no current position, but your fact bank has one.",
                fact_bank=f"{current.title} at {current.org}, {date_range(current)}",
                fact_ids=[current.id],
            )
        )  # fmt: skip
    for n, p in enumerate(extra):
        issues.append(
            CoachIssue(
                id=f"li-role-{n}", area="missing",
                text=f"{p.title} at {p.company} is on LinkedIn but not in your fact bank.",
                linkedin=f"{p.title} at {p.company}, {_pos_dates(p)}",
                add_role=p,
            )
        )  # fmt: skip
    # Location (COACH-2)
    places = [
        loc
        for loc in (pref.locations if pref else []) or []
        if fold(loc) not in ("remote", "anywhere")
    ]
    wanted = (contact.location if contact and contact.location else "") or (
        places[0] if places else ""
    )
    if wanted and not profile.location:
        edits.append(
            CoachEdit(id="location", section="Location", title="Set your location",
                      suggested=wanted, why="Recruiters filter by location; yours is empty.")
        )  # fmt: skip
    elif wanted and profile.location:
        loc = fold(profile.location)
        if not any(fold(w).split(",")[0].strip() in loc for w in [wanted, *places]):
            edits.append(
                CoachEdit(
                    id="location", section="Location", title="Update your location",
                    current=profile.location, suggested=wanted,
                    why="Your LinkedIn location isn't one of the places you're searching in.",
                )
            )  # fmt: skip

    # Skills (COACH-2 pinned skills, COACH-3, COACH-5)
    li = {sk.canon(s): s for s in profile.skills}
    missing = [s for s in skills if not sk.covers(sk.canon(s), li) and sk.canon(s) not in li]
    jd_have = [s for s in skills if any(sk.canon(s) == c for c, _s, _n in jd)]
    if missing:
        first = [s for s in missing if s in jd_have] + [s for s in missing if s not in jd_have]
        edits.append(
            CoachEdit(
                id="skills-add", section="Skills", title=f"Add {_n(len(first), 'skill')}",
                suggested="\n".join(first[:30]),
                why="These are in your fact bank but not on LinkedIn. The ones your saved jobs "
                "ask for most come first.",
                fact_ids=_skill_facts(bank, first[:30]),
            )
        )  # fmt: skip
    top = jd_have[:5] or skills[:5]
    shown_top = {sk.canon(s) for s in profile.top_skills}
    if (
        top
        and (profile.source == "pdf" or not profile.top_skills)
        and not {sk.canon(s) for s in top} <= shown_top
    ):
        edits.append(
            CoachEdit(
                id="skills-top", section="Skills", title="Feature these as your top skills",
                current=", ".join(profile.top_skills), suggested="\n".join(top),
                why="Pin up to five skills (Skills, then the pin, or Top skills in About). "
                "These are the ones your saved jobs ask for most that you have.",
                fact_ids=_skill_facts(bank, top),
            )
        )  # fmt: skip
    have = bank.skills
    not_in_bank = [
        s for s in profile.skills if sk.canon(s) not in have and not sk.covers(sk.canon(s), have)
    ]
    if not_in_bank:
        issues.append(
            CoachIssue(
                id="li-skills", area="skills",
                text=f"{_n(len(not_in_bank), 'skill')} on LinkedIn "
                + ("isn't" if len(not_in_bank) == 1 else "aren't")
                + " in your fact bank or resume.",
                linkedin=", ".join(not_in_bank[:20]), add_skills=not_in_bank[:40],
            )
        )  # fmt: skip

    # The resume's header against LinkedIn (COACH-5)
    if contact and contact.location and profile.location:
        a, b = fold(contact.location).split(",")[0].strip(), fold(profile.location)
        if a and a not in b:
            issues.append(
                CoachIssue(
                    id="resume-location", area="location",
                    text="Your resume and LinkedIn give different locations.",
                    linkedin=profile.location, fact_bank=contact.location,
                )
            )  # fmt: skip

    # Education (COACH-2)
    edu = [f for f in bank.top(in_resume=False) if f.kind == "education"]
    li_edu = fold(" ".join(profile.education))
    for f in edu:
        school = fold(f.org or f.title)
        if school and school.split()[0] not in li_edu:
            edits.append(
                CoachEdit(
                    id=f"edu-{f.id}", section="Education", title=f"Add {f.org or f.title}",
                    suggested=f"School: {f.org}\nDegree: {f.title}\nDates: {date_range(f)}"
                    + (f"\n{f.text}" if f.text else ""),
                    why="It's in your fact bank but not on LinkedIn.", fact_ids=[f.id],
                )
            )  # fmt: skip
    return edits, issues


def jd_table(jd, profile: LinkedInProfile, bank: tailor.Bank) -> list[JdSkill]:
    li = {sk.canon(s): s for s in profile.skills}
    return [
        JdSkill(
            skill=shown,
            count=n,
            on_linkedin=c in li or sk.covers(c, li),
            in_fact_bank=bool(tailor.evidence(bank, c)),
        )
        for c, shown, n in jd
    ]


# --- re-upload reminders (COACH-6) -------------------------------------------------------------


def latest(db: Session, user_id: int) -> Document | None:
    return db.scalars(
        select(Document)
        .where(Document.user_id == user_id, Document.kind == KIND)
        .order_by(Document.created_at.desc(), Document.id.desc())
        .limit(1)
    ).first()


def _aware(dt: datetime) -> datetime:
    from datetime import UTC

    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def reminder(
    db: Session, user: User, reminded_at: datetime | None, now: datetime | None = None
) -> str:
    """Why the user should re-upload their profile now, or ''. Monthly, and sooner when
    skills the saved jobs keep asking for weren't on the profile last time."""
    now = now or now_utc()
    if reminded_at is not None and now - _aware(reminded_at) < REMIND_GAP:
        return ""
    doc = latest(db, user.id)
    if doc is None:
        has_facts = db.scalar(select(Fact.id).where(Fact.user_id == user.id).limit(1))
        if not has_facts or (reminded_at and now - _aware(reminded_at) < REMIND_EVERY):
            return ""
        return "Upload your LinkedIn profile to the LinkedIn coach for a check-up."
    age = now - _aware(doc.created_at)
    if age >= REMIND_EVERY:
        return (
            f"It's been {age.days} days since your LinkedIn check-up. Save your profile as PDF "
            "and upload it to the LinkedIn coach again."
        )
    if age < REMIND_GAP:
        return ""
    known = {sk.canon(s["skill"]) for s in doc.content.get("jd_skills") or []}
    on_li = {sk.canon(s) for s in (doc.content.get("profile") or {}).get("skills") or []}
    pref = db.get(Preference, user.id)
    top, _basis, _n = jd_skills(db, user, pref, now)
    fresh = [shown for c, shown, n in top[:10] if n >= 3 and c not in known and c not in on_li]
    if fresh:
        return (
            f"New skills keep coming up in your saved jobs ({', '.join(fresh[:4])}). Upload your "
            "LinkedIn profile to the coach again to see where they fit."
        )
    return ""
