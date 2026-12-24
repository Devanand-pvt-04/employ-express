"""The fit score: hard filters from preferences (MATCH-3), then a 0 to 100 score with reasons
(MATCH-2). docs/scoring.md explains it in plain words; keep the two in step.

Everything here is plain code over the user's preferences and fact bank, so a score can always
be explained. The AI only reads the description (parse.py); when it hasn't, the same scoring
runs on keywords found in the text. Company size and brand are never looked at (MATCH-4).

The rules, the same for every source:
1. Each criterion earns a share of its weight. What the posting doesn't say earns a neutral
   share (UNKNOWN): never full marks, never zero.
2. Criteria that can't apply (you set no experience band, no pay is shown) are left out and the
   rest scaled to 100, so scores compare across jobs and a perfect job reaches 100.
3. A failed core check caps the score, however well the rest adds up: a title outside the target
   roles, a senior job for an early-career user, or most required skills missing.
4. A job known only from a snippet can't score as high as one whose description was read.
"""

import json
import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.discovery.text import content_hash, normalize_company
from app.matching import places, titles
from app.matching import skills as sk
from app.models import Company, Fact, Job, Preference

W_TITLE, W_SKILLS, W_EXP, W_PLACE, W_KEYWORDS, W_PAY = 25, 40, 15, 10, 10, 10
UNKNOWN = 0.6
ENOUGH_SKILLS = 0.8  # knowing this share of the skills asked for earns full marks
# The most a job can score when a core check fails. Off target, it also stays below what the AI
# reads (run.PREFILTER_MIN), so the free quota goes to jobs that could fit.
OFF_TARGET_CAP = 30
# Senior for an early-career user, or most required skills missing: under the default threshold.
WEAK_CAP = 55
SNIPPET_CAP = 75
EARLY_CAREER_YEARS = 4  # a band ending below this is early career: senior titles are out of reach
_ORDER = ["title", "skills", "experience", "keywords", "pay", "place", "snippet"]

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
            "v": 3,  # bump when the scoring changes, so every job is scored again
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
    """The criteria that apply to one job, the reasons and the caps."""

    points: float = 0
    weight: float = 0
    cap: int = 100
    good: list[tuple[str, str]] = field(default_factory=list)  # (kind, text)
    bad: list[tuple[str, str]] = field(default_factory=list)
    filters: list[str] = field(default_factory=list)

    def add(self, weight: float, share: float) -> None:
        self.weight += weight
        self.points += weight * share

    def limit(self, cap: int) -> None:
        self.cap = min(self.cap, cap)

    @property
    def score(self) -> int:
        full = round(100 * self.points / self.weight) if self.weight else 0
        return max(0, min(self.cap, full))


def _place(s: _Sheet, p: Profile, job: Job, parsed: dict) -> None:
    mode = parsed.get("work_mode") or job.work_mode or ""
    location = job.location or parsed.get("location") or ""
    text = places.place(location)
    remote = mode == "remote" or (not mode and (text in places.REMOTE_WORDS or "remote" in text))
    share = UNKNOWN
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
            share = 1.0
            s.good.append(("place", "Remote"))
    elif not p.places:
        return  # nothing to compare with
    elif not text or places.is_vague(location, p.country) and not places.wanted(p.places, location):
        pass  # which city isn't said
    elif places.wanted(p.places, location):
        share = 1.0
        s.good.append(("place", f"In {location}"))
    else:
        s.filters.append(f"Location {location} isn't one of your locations")
    s.add(W_PLACE, share)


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
    share = UNKNOWN
    if lo is not None and p.exp_max is not None and lo > p.exp_max + 1:
        s.filters.append(f"Asks for {asked}; your band is {_band(p)}")
    elif hi is not None and p.exp_min is not None and hi < p.exp_min - 1:
        s.filters.append(f"Asks for {asked}; your band is {_band(p)}")
    elif known:
        within = (p.exp_max is None or (lo or 0) <= p.exp_max) and (
            p.exp_min is None or hi is None or hi >= p.exp_min
        )
        if within:
            share = 1.0
            s.good.append(("experience", f"Asks for {asked}, within your band"))
        else:
            share = 1 / 3
            s.bad.append(
                ("experience", f"Asks for {asked}, a little outside your band ({_band(p)})")
            )
    if early and senior:
        if known:
            share = min(share, 2 / 3)
            s.bad.append(("experience", "The title reads senior"))
        else:
            share = 0
            s.limit(WEAK_CAP)
            s.bad.append(("experience", f"The title reads senior; your band is {_band(p)}"))
    elif early and not known and parsed.get("seniority") in ("senior", "lead"):
        share = 0
        s.limit(WEAK_CAP)
        s.bad.append(("experience", f"The description reads senior; your band is {_band(p)}"))
    elif (p.exp_min or 0) >= 1 and not known and titles.is_intern(job.title):
        share = 0
        s.limit(WEAK_CAP)
        s.bad.append(("experience", f"It's an internship; your band is {_band(p)}"))
    s.add(W_EXP, share)


def _title(s: _Sheet, p: Profile, job: Job) -> None:
    if not p.roles:
        s.add(W_TITLE, UNKNOWN)
        return
    share, good, why = titles.fit(p.roles, p.skills, job.title)
    (s.good if good else s.bad).append(("title", why))
    if share < titles.NEAR:
        s.limit(OFF_TARGET_CAP)
    s.add(W_TITLE, share)


def _skills(s: _Sheet, p: Profile, job: Job, parsed: dict, text: str) -> None:
    if not p.skills:
        s.add(W_SKILLS, UNKNOWN)
        s.bad.append(("skills", "Add tech stacks in Preferences to score skills"))
        return
    req = parsed.get("required_skills") or []
    nice = parsed.get("nice_to_have_skills") or []
    if req or nice:
        have = [x for x in req if sk.knows(x, p.skills)]
        miss = [x for x in req if x not in have]
        nice_have = [x for x in nice if sk.knows(x, p.skills)]
        if req:
            req_share = min(1.0, len(have) / len(req) / ENOUGH_SKILLS)
            nice_share = len(nice_have) / len(nice) if nice else req_share
            share = 0.85 * req_share + 0.15 * nice_share
            if have:
                shown = f"Has {len(have)} of {len(req)} required skills: {_list(have)}"
                s.good.append(("skills", shown))
            if miss:
                s.bad.append(("skills", f"Missing required: {_list(miss, 4)}"))
            if len(req) >= 3 and len(have) < len(req) / 3:
                s.limit(WEAK_CAP)
        else:
            share = 0.5 + 0.5 * len(nice_have) / len(nice)
        if nice_have:
            s.good.append(("skills", f"Nice to have that you know: {_list(nice_have, 4)}"))
        s.add(W_SKILLS, share)
        return
    # Not read by the AI yet: compare with every technology the text names.
    found = sk.find_in_text(p.skills, text)
    if found:
        s.good.append(("skills", f"Mentions your skills: {_list(found)}"))
    if job.partial:
        # A line or two seldom lists the skills, so the ones it leaves out aren't missing.
        s.add(W_SKILLS, min(1.0, UNKNOWN + 0.1 * len(found)))
        return
    named = sk.find_in_text({c: c for c in sk.VOCABULARY}, text)
    unknown = [c for c in named if not sk.knows(c, p.skills)]
    if not found and not unknown:
        s.add(W_SKILLS, UNKNOWN)
        s.bad.append(("skills", "The description names no technologies"))
        return
    known = len(set(named) | {sk.canon(f) for f in found}) - len(unknown)
    s.add(W_SKILLS, min(1.0, known / (known + len(unknown)) / ENOUGH_SKILLS))
    if not found:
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
    s.add(W_PAY, min(1.0, yearly / p.expected_pay) ** 2)


def score_job(p: Profile, job: Job, company: Company) -> Result:
    parsed = (job.jd_parsed if not job.partial else None) or {}
    text = f"{job.title}\n{job.jd_text or ''}"
    s = _Sheet()

    # Hard filters (MATCH-3); the experience, location and work mode ones are found on the way.
    if normalize_company(company.name) in p.excluded_companies:
        s.filters.append(f"{company.name} is on your excluded companies list")
    for word in p.exclude:
        if _kw_hit(word, text):
            s.filters.append(f"Mentions “{word}”, which is on your exclude list")
            break

    _place(s, p, job, parsed)
    _experience(s, p, job, parsed)
    _title(s, p, job)
    _skills(s, p, job, parsed, text)
    _pay(s, p, parsed)
    if p.include:
        hits = [k for k in p.include if _kw_hit(k, text)]
        if hits:
            s.good.append(("keywords", f"Mentions {_list(hits, 3)}"))
        s.add(W_KEYWORDS, 1.0 if hits else UNKNOWN if job.partial else 0.0)
    if job.partial:
        s.limit(SNIPPET_CAP)
        s.bad.append(
            ("snippet", "Scored from a short snippet, so the skills it asks for aren't known")
        )

    reasons = [{"good": False, "text": f, "kind": "filter", "filter": True} for f in s.filters]
    for ok, items in ((True, s.good), (False, s.bad)):
        for kind, t in sorted(items, key=lambda kt: _ORDER.index(kt[0])):
            reasons.append({"good": ok, "text": t, "kind": kind})
    source = "ai" if parsed else "keywords"
    return Result(score=s.score, reasons=reasons, filtered=bool(s.filters), source=source)
