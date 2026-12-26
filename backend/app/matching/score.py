"""The fit score: hard filters from preferences (MATCH-3), then a 0 to 100 score with reasons
(MATCH-2). docs/scoring.md explains it in plain words; keep the two in step.

Everything here is plain code over the user's preferences and fact bank, so a score can always
be explained. The AI only reads the description (parse.py); when it hasn't, the same scoring
runs on keywords found in the text. Company size and brand are never looked at (MATCH-4).

The rules, the same for every source:
1. The essentials multiply: role x experience x skills. A strong title can't make up for a
   missing core skill, as it could if they were added.
2. Skills are led by the job's core skills, the few it is really about. The rest of the
   required ones count less.
3. A failed core check also limits the score: most core skills missing, a senior job for an
   early-career user, a job only students can take.
4. A job whose requirements aren't known (a snippet, a description the AI hasn't read or that
   states none) is "not checked": it can't pass NOT_CHECKED, and is listed separately.
5. What only decides between equal jobs (nice-to-have skills, include keywords, pay) goes in
   `bonus`, never in the score. Place and work mode only rule jobs out.
"""

import json
import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.discovery.text import content_hash, normalize_company
from app.matching import parse, places, titles
from app.matching import skills as sk
from app.models import Company, Fact, Job, Preference

CORE_SHARE = 0.7  # of the skills part; the other required skills make up the rest
SKILLS_POWER = 0.75  # softens the skills part: few people know everything a posting lists
EXP_UNSTATED, EXP_NEAR = 0.8, 0.6
ENOUGH_SKILLS = 0.8  # on keywords, knowing this share of the technologies named is enough
# The most a job can score when a core check fails.
STUDENTS_CAP = 20
CORE_CAP = 35  # fewer than half of the core skills known
SENIOR_CAP = 45
NOT_CHECKED = 50
EARLY_CAREER_YEARS = 4  # a band ending below this is early career: senior titles are out of reach
_ORDER = ["unchecked", "title", "skills", "experience", "keywords", "pay", "place"]

_N = r"(\d{1,2}(?:\.\d)?)\s*(?:\+|plus)?\s*(?:(?:-|–|to)\s*(\d{1,2})\s*\+?\s*)?(?:years?|yrs?)"
_YEARS = [
    # "3+ years of backend experience", "2-4 yrs exp"
    re.compile(
        rf"{_N}(?:'s|’s|’|')?\s*(?:of\s+)?(?:[\w/&,.+#-]+\s+){{0,5}}?(?:experience|exp\b)", re.I
    ),
    # "Experience: 2-4 years", "Experience required - 3+ yrs"
    re.compile(
        rf"\bexperience\b(?:\s+(?:required|needed|level|range))?\s*(?:[:\-–]|of|is)?\s*{_N}", re.I
    ),
]
# "Our team has 20 years of experience" is about the company.
_ABOUT_THEM = re.compile(
    r"\b(?:our|we have|we've|we’ve|founders?|combined|collective|founded|company has)\b[^.\n]*$",
    re.I,
)
# A job card's own line for it: "2-5 Yrs", "3+ years". Only a whole line counts.
_CARD_YEARS = re.compile(
    r"\s*(\d{1,2})\s*(?:\+|(?:-|–|to)\s*(\d{1,2}))?\s*(?:years?|yrs?)\.?\s*", re.I
)


@dataclass
class Profile:
    """What scoring reads for one user."""

    roles: list[tuple[str, set[str]]] = field(default_factory=list)  # (shown, titles.words)
    skills: dict[str, str] = field(default_factory=dict)  # canonical -> shown
    exp_min: float | None = None
    exp_max: float | None = None
    places: list[str] = field(default_factory=list)  # canonical places, remote excluded
    remote_ok: bool = True
    work_modes: list[str] = field(default_factory=list)
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    excluded_companies: set[str] = field(default_factory=set)
    country: str = "in"  # where the user lives, for remote jobs tied to a country
    expected_pay: float | None = None  # a year
    currency: str = "INR"

    def signature(self) -> str:
        data = {
            "roles": [[r, sorted(w)] for r, w in self.roles],
            "skills": sorted(self.skills),
            "exp": [self.exp_min, self.exp_max],
            "places": self.places,
            "remote_ok": self.remote_ok,
            "modes": self.work_modes,
            "inc": self.include,
            "exc": self.exclude,
            "cos": sorted(self.excluded_companies),
            "country": self.country,
            "pay": [self.expected_pay, self.currency],
            "v": 4,  # bump when the scoring changes, so every job is scored again
        }
        return content_hash(json.dumps(data, sort_keys=True))


def load_profile(db: Session, user_id: int) -> Profile:
    pref = db.get(Preference, user_id) or Preference(user_id=user_id)
    p = Profile(
        exp_min=pref.exp_min,
        exp_max=pref.exp_max,
        country=(pref.search_country or "in").lower(),
        expected_pay=pref.expected_ctc or None,
        currency=(pref.currency or "INR").upper(),
    )
    if p.expected_pay and p.currency == "INR" and p.expected_pay < 1000:
        p.expected_pay *= 100_000  # typed in lakhs
    for role in pref.roles or []:
        for t in [role.get("title", "")] + list(role.get("synonyms") or []):
            words = titles.words(t)
            if words:
                p.roles.append((t.strip(), words))
    # Target stacks first, so they're the names shown; then every skill in the fact bank.
    names = list(pref.stacks or [])
    for f in db.scalars(select(Fact).where(Fact.user_id == user_id)):
        names.extend(f.tags or [])
        if f.kind == "skill" and not f.tags and f.title:
            names.append(f.title)
    for n in names:
        c = sk.canon(n)
        if c and c not in p.skills and len(c) <= 60:
            p.skills[c] = n.strip()
    for loc in pref.locations or []:
        place = places.place(loc)
        if place in places.REMOTE_WORDS:
            continue
        if place:
            p.places.append(place)
    modes = list(pref.work_modes or [])
    p.work_modes = modes
    p.remote_ok = (not modes) or "remote" in modes
    if any(places.place(loc) in places.REMOTE_WORDS for loc in pref.locations or []):
        p.remote_ok = True
    p.include = [k for k in pref.include_keywords or [] if k.strip()]
    p.exclude = [k for k in pref.exclude_keywords or [] if k.strip()]
    p.excluded_companies = {normalize_company(c) for c in pref.excluded_companies or []} - {""}
    return p


@dataclass
class Result:
    score: int
    reasons: list[dict]
    filtered: bool
    source: str  # ai / keywords
    checked: bool = False  # the job's requirements are known, so the score can be relied on
    bonus: int = 0  # 0 to 100, orders jobs with the same score


def _span(m: re.Match) -> tuple[float | None, float | None] | None:
    lo, hi = float(m.group(1)), float(m.group(2)) if m.group(2) else None
    return (lo, hi) if lo <= 30 and (hi is None or lo <= hi <= 40) else None


def years_from_text(text: str) -> tuple[float | None, float | None]:
    """The first years of experience the text asks for: "3+ years of experience", "Experience:
    2-4 yrs". What the company says about its own years is skipped."""
    text = text or ""
    hits = sorted((m for p in _YEARS for m in p.finditer(text)), key=lambda m: m.start())
    for m in hits:
        if _ABOUT_THEM.search(text[max(0, m.start() - 60) : m.start()]):
            continue
        if span := _span(m):
            return span
    return None, None


def years_from_card(text: str) -> tuple[float | None, float | None]:
    """The experience line of an alert's job card ("Zentro · 2-5 Yrs · Hyderabad")."""
    for part in re.split(r"[·|\n]", text or ""):
        if (m := _CARD_YEARS.fullmatch(part)) and (span := _span(m)):
            return span
    return None, None


def _fmt_years(lo: float | None, hi: float | None) -> str:
    def n(x: float) -> str:
        return f"{x:g}"

    if lo is not None and hi is not None:
        return f"{n(lo)} to {n(hi)} years"
    if lo is not None:
        return f"{n(lo)}+ years"
    return f"up to {n(hi)} years" if hi is not None else ""


def _band(p: Profile) -> str:
    return _fmt_years(p.exp_min, p.exp_max) or "any"


def _list(items: list[str], n: int = 5) -> str:
    shown = ", ".join(items[:n])
    return shown + (f" and {len(items) - n} more" if len(items) > n else "")


def _kw_hit(word: str, text: str) -> bool:
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(word.lower())}(?![a-z0-9])", text.lower()))


@dataclass
class _Sheet:
    """One job's essentials (each 0 to 1), the reasons and the limits."""

    role: float = 1.0
    experience: float = 1.0
    skills: float = 1.0
    checked: bool = False
    cap: int = 100
    extras: list[float] = field(default_factory=list)  # each 0 to 1
    good: list[tuple[str, str]] = field(default_factory=list)  # (kind, text)
    bad: list[tuple[str, str]] = field(default_factory=list)
    filters: list[str] = field(default_factory=list)

    def limit(self, cap: int) -> None:
        self.cap = min(self.cap, cap)

    @property
    def score(self) -> int:
        top = 100 if self.checked else NOT_CHECKED
        full = top * self.role * self.experience * self.skills**SKILLS_POWER
        return max(0, min(self.cap, round(full)))

    @property
    def bonus(self) -> int:
        return round(100 * sum(self.extras) / len(self.extras)) if self.extras else 0


def _place(s: _Sheet, p: Profile, job: Job, parsed: dict) -> None:
    mode = parsed.get("work_mode") or job.work_mode or ""
    location = job.location or parsed.get("location") or ""
    text = places.place(location)
    remote = mode == "remote" or (not mode and (text in places.REMOTE_WORDS or "remote" in text))
    if p.work_modes and mode and mode not in p.work_modes:
        shown = {"onsite": "on-site"}.get(mode, mode)
        s.filters.append(f"It's {shown}; you want {', '.join(p.work_modes)}")
    elif remote:
        reach = places.remote_open_to(p.country, location)
        if not p.remote_ok and not (p.places and places.wanted(p.places, location)):
            s.filters.append("It's remote, which isn't one of your work modes")
        elif reach is False and not places.wanted(p.places, location):
            s.filters.append(f"Remote, but tied to another country ({location})")
        elif reach is None:
            s.bad.append(("place", f"Remote; check it's open to your country ({location})"))
        else:
            s.good.append(("place", "Remote"))
    elif not p.places:
        return  # nothing to compare with
    elif not text or places.is_vague(location, p.country) and not places.wanted(p.places, location):
        pass  # which city isn't said
    elif places.wanted(p.places, location):
        s.good.append(("place", f"In {location}"))
    else:
        s.filters.append(f"Location {location} isn't one of your locations")


def _experience(s: _Sheet, p: Profile, job: Job, parsed: dict) -> None:
    lo, hi = parsed.get("years_min"), parsed.get("years_max")
    if lo is None and hi is None:
        lo, hi = years_from_text(job.jd_text)
    if job.partial and lo is None and hi is None:
        lo, hi = years_from_card(job.jd_text)
    asked, known = _fmt_years(lo, hi), lo is not None or hi is not None
    early = p.exp_max is not None and p.exp_max < EARLY_CAREER_YEARS
    senior = titles.is_senior(job.title)
    if p.exp_min is None and p.exp_max is None:
        return
    level = parsed.get("seniority")
    if lo is not None and p.exp_max is not None and lo > p.exp_max + 1:
        s.filters.append(f"Asks for {asked}; your band is {_band(p)}")
    elif hi is not None and p.exp_min is not None and hi < p.exp_min - 1:
        s.filters.append(f"Asks for {asked}; your band is {_band(p)}")
    elif known:
        within = (p.exp_max is None or (lo or 0) <= p.exp_max) and (
            p.exp_min is None or hi is None or hi >= p.exp_min
        )
        if within:
            s.good.append(("experience", f"Asks for {asked}, within your band"))
        else:
            s.experience = EXP_NEAR
            s.bad.append(
                ("experience", f"Asks for {asked}, a little outside your band ({_band(p)})")
            )
    elif early and level == "entry":
        s.good.append(("experience", "Entry level"))
    elif s.checked:
        s.experience = EXP_UNSTATED
    if early and senior:
        s.limit(SENIOR_CAP)
        s.bad.append(("experience", f"The title reads senior; your band is {_band(p)}"))
    elif early and level in ("senior", "lead"):
        s.limit(SENIOR_CAP)
        s.bad.append(("experience", f"The description reads senior; your band is {_band(p)}"))
    elif (p.exp_min or 0) >= 1 and not known and titles.is_intern(job.title):
        s.limit(SENIOR_CAP)
        s.bad.append(("experience", f"It's an internship; your band is {_band(p)}"))


def _title(s: _Sheet, p: Profile, job: Job) -> None:
    if not p.roles:
        s.role = titles.NEAR
        return
    s.role, good, why = titles.fit(p.roles, p.skills, job.title)
    (s.good if good else s.bad).append(("title", why))


def _students(s: _Sheet, p: Profile, parsed: dict) -> None:
    looking = any(titles.is_intern(shown) for shown, _ in p.roles)
    if parsed.get("students_only") and not looking:
        s.limit(STUDENTS_CAP)
        s.bad.append(("experience", "Only open to current students"))


def _share(skills: list[str], have: dict[str, str]) -> float:
    return sum(sk.credit(x, have) for x in skills) / len(skills)


def _skills(s: _Sheet, p: Profile, parsed: dict) -> None:
    """The skills part, from what the AI read. Only here does a job become checked."""
    req = parsed.get("required_skills") or []
    if not req:
        s.bad.append(("unchecked", "Not checked: the description doesn't say what it requires"))
        return
    s.checked = True
    core = parsed.get("core_skills") or []
    other = [x for x in req if x not in core]
    if core and other:
        s.skills = CORE_SHARE * _share(core, p.skills) + (1 - CORE_SHARE) * _share(other, p.skills)
    else:
        s.skills = _share(core or other, p.skills)
    core_miss = [x for x in core if not sk.knows(x, p.skills)]
    if core and _share(core, p.skills) < 0.5:
        s.limit(CORE_CAP)
    have = [x for x in req if sk.knows(x, p.skills)]
    other_miss = [x for x in other if x not in have]
    if core_miss:
        s.bad.append(("skills", f"Missing core: {_list(core_miss, 4)}"))
    if have:
        shown = f"Has {len(have)} of {len(req)} required skills: {_list(have)}"
        s.good.append(("skills", shown))
    if other_miss:
        s.bad.append(("skills", f"Missing required: {_list(other_miss, 4)}"))


def _keywords(s: _Sheet, p: Profile, job: Job, text: str) -> None:
    """The skills part when the AI hasn't read the job: from the technologies the text names.
    It only decides what is read first; the job stays not checked."""
    found = sk.find_in_text(p.skills, text)
    if found:
        s.good.append(("skills", f"Mentions your skills: {_list(found)}"))
    if job.partial:
        # A line or two seldom lists the skills, so the ones it leaves out aren't missing.
        s.bad.append(("unchecked", "Not checked: only a short snippet is known"))
        return
    s.bad.append(("unchecked", "Not checked: the AI hasn't read the description yet"))
    named = sk.find_in_text({c: c for c in sk.VOCABULARY}, text)
    unknown = [c for c in named if not sk.knows(c, p.skills)]
    known = len(set(named) | {sk.canon(f) for f in found}) - len(unknown)
    if known + len(unknown):
        s.skills = min(1.0, known / (known + len(unknown)) / ENOUGH_SKILLS)
    if unknown and not found:
        s.bad.append(("skills", "Mentions none of your skills"))


def _pay(s: _Sheet, p: Profile, parsed: dict) -> None:
    pay = parsed.get("salary") or {}
    top = pay.get("max") or pay.get("min")
    if not (p.expected_pay and top and pay.get("currency") == p.currency):
        return
    yearly = top * {"year": 1, "month": 12}.get(pay.get("period") or "", 0)
    if yearly <= 0:
        return
    if yearly >= p.expected_pay:
        s.good.append(("pay", "Pay reaches what you expect"))
    else:
        s.bad.append(("pay", "Pay tops out below what you expect"))
    s.extras.append(min(1.0, yearly / p.expected_pay))


def _extras(s: _Sheet, p: Profile, parsed: dict, text: str) -> None:
    if p.include:
        hits = [k for k in p.include if _kw_hit(k, text)]
        if hits:
            s.good.append(("keywords", f"Mentions {_list(hits, 3)}"))
        s.extras.append(1.0 if hits else 0.0)
    if nice := parsed.get("nice_to_have_skills") or []:
        have = [x for x in nice if sk.knows(x, p.skills)]
        if have:
            s.good.append(("skills", f"Nice to have that you know: {_list(have, 4)}"))
        s.extras.append(len(have) / len(nice))
    _pay(s, p, parsed)


def score_job(p: Profile, job: Job, company: Company) -> Result:
    parsed = (job.jd_parsed if not job.partial else None) or {}
    if parsed.get("v") != parse.VERSION:
        parsed = {}  # read before core skills were asked for: waits to be read again
    text = f"{job.title}\n{job.jd_text or ''}"
    s = _Sheet()

    # Hard filters (MATCH-3); the experience, location and work mode ones are found on the way.
    if normalize_company(company.name) in p.excluded_companies:
        s.filters.append(f"{company.name} is on your excluded companies list")
    for word in p.exclude:
        if _kw_hit(word, text):
            s.filters.append(f"Mentions “{word}”, which is on your exclude list")
            break

    if not p.skills:
        s.bad.append(("unchecked", "Not checked: add tech stacks in Preferences to score skills"))
    elif parsed:
        _skills(s, p, parsed)
    else:
        _keywords(s, p, job, text)
    _place(s, p, job, parsed)
    _experience(s, p, job, parsed)
    _title(s, p, job)
    _students(s, p, parsed)
    _extras(s, p, parsed, text)

    reasons = [{"good": False, "text": f, "kind": "filter", "filter": True} for f in s.filters]
    for ok, items in ((True, s.good), (False, s.bad)):
        for kind, t in sorted(items, key=lambda kt: _ORDER.index(kt[0])):
            reasons.append({"good": ok, "text": t, "kind": kind})
    return Result(
        score=s.score,
        reasons=reasons,
        filtered=bool(s.filters),
        source="ai" if parsed else "keywords",
        checked=s.checked,
        bonus=s.bonus,
    )
