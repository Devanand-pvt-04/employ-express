"""The fit score: hard filters from preferences (MATCH-3), then a 0 to 100 score with reasons
(MATCH-2).

Everything here is plain code over the user's preferences and fact bank, so a score can always
be explained. The AI only reads the description (parse.py); when it hasn't, the same scoring
runs on keywords found in the text. Company size and brand are never looked at (MATCH-4).

Points: title 25, skills 40, experience 15, location and work mode 10, include keywords 10.
"""

import json
import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.discovery.text import content_hash, fold, normalize_company, normalize_title
from app.matching import skills as sk
from app.models import Company, Fact, Job, Preference

W_TITLE, W_SKILLS, W_EXP, W_PLACE, W_KEYWORDS = 25, 40, 15, 10, 10
# Without the AI's reading, missing skills can't be seen: keyword matches earn at most this share.
KEYWORD_SKILL_CAP = 0.7
# An alert email or search result shows a line or two, seldom the skills. Skills it doesn't
# mention are unknown, not missing: they earn this share, and each one mentioned adds a bit.
SNIPPET_SKILL_SHARE = 0.6
_ORDER = ["title", "skills", "experience", "keywords", "place", "snippet"]

_SENIOR_WORDS = {
    "senior", "staff", "principal", "lead", "architect", "manager", "director", "head", "vp",
}  # fmt: skip
# Title words too common to say anything on their own.
_GENERIC_TITLE_WORDS = {
    "engineer", "developer", "software", "senior", "junior", "lead", "staff", "principal", "i",
    "ii", "iii", "iv", "associate", "and", "of", "the", "a", "development", "intern", "sr",
    "specialist", "consultant", "member", "technical", "team",
}  # fmt: skip
_REMOTE_PLACES = {"remote", "anywhere", "work from home", "wfh"}
_CITY_ALIASES = {
    "bangalore": "bengaluru", "gurgaon": "gurugram", "bombay": "mumbai", "madras": "chennai",
    "calcutta": "kolkata", "new delhi": "delhi", "trivandrum": "thiruvananthapuram",
    "cochin": "kochi", "ncr": "delhi ncr", "pune city": "pune",
}  # fmt: skip
# So that a location preference of a country matches postings that name only a city.
_COUNTRY_CITIES = {
    "india": {
        "bengaluru", "mumbai", "delhi", "gurugram", "noida", "hyderabad", "chennai", "pune",
        "kolkata", "ahmedabad", "kochi", "thiruvananthapuram", "jaipur", "chandigarh",
        "coimbatore", "indore", "mysuru", "mysore", "nagpur", "bhubaneswar", "vadodara",
        "visakhapatnam", "lucknow", "goa", "navi mumbai", "thane", "mohali", "surat",
    },
}  # fmt: skip
_YEARS = re.compile(
    r"(\d{1,2}(?:\.\d)?)\s*(?:\+|plus)?\s*(?:(?:-|–|to)\s*(\d{1,2})\s*\+?\s*)?"
    r"(?:years?|yrs?)(?:'s)?\s*(?:of\s+)?(?:\w+\s+){0,3}?(?:experience|exp\b)",
    re.I,
)
# A job card's own line for it: "2-5 Yrs", "3+ years". Only a whole line counts.
_CARD_YEARS = re.compile(
    r"\s*(\d{1,2})\s*(?:\+|(?:-|–|to)\s*(\d{1,2}))?\s*(?:years?|yrs?)\.?\s*", re.I
)


@dataclass
class Profile:
    """What scoring reads for one user."""

    roles: list[tuple[str, set[str]]] = field(default_factory=list)  # (shown, title words)
    skills: dict[str, str] = field(default_factory=dict)  # canonical -> shown
    exp_min: float | None = None
    exp_max: float | None = None
    places: list[str] = field(default_factory=list)  # canonical places, remote excluded
    remote_ok: bool = True
    work_modes: list[str] = field(default_factory=list)
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    excluded_companies: set[str] = field(default_factory=set)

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
            "v": 2,  # bump when the scoring changes, so every job is scored again
        }
        return content_hash(json.dumps(data, sort_keys=True))


def _place(text: str) -> str:
    t = fold(text)
    for alias, city in _CITY_ALIASES.items():
        t = re.sub(rf"\b{alias}\b", city, t)
    return t


def load_profile(db: Session, user_id: int) -> Profile:
    pref = db.get(Preference, user_id) or Preference(user_id=user_id)
    p = Profile(exp_min=pref.exp_min, exp_max=pref.exp_max)
    for role in pref.roles or []:
        for t in [role.get("title", "")] + list(role.get("synonyms") or []):
            words = set(normalize_title(t).split())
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
        place = _place(loc)
        if place in _REMOTE_PLACES:
            continue
        if place:
            p.places.append(place)
    modes = list(pref.work_modes or [])
    p.work_modes = modes
    p.remote_ok = (not modes) or "remote" in modes
    if any(_place(loc) in _REMOTE_PLACES for loc in pref.locations or []):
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


def years_from_text(text: str) -> tuple[float | None, float | None]:
    """The first "3+ years of experience" or "2-4 yrs experience" in the text."""
    for m in _YEARS.finditer(text or ""):
        lo = float(m.group(1))
        hi = float(m.group(2)) if m.group(2) else None
        if lo <= 30 and (hi is None or lo <= hi <= 40):
            return lo, hi
    return None, None


def years_from_card(text: str) -> tuple[float | None, float | None]:
    """The experience line of an alert's job card ("Zentro · 2-5 Yrs · Hyderabad")."""
    for part in re.split(r"[·|\n]", text or ""):
        if m := _CARD_YEARS.fullmatch(part):
            lo, hi = float(m.group(1)), float(m.group(2)) if m.group(2) else None
            if lo <= 30 and (hi is None or lo <= hi <= 40):
                return lo, hi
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


def score_job(p: Profile, job: Job, company: Company) -> Result:
    parsed = job.jd_parsed if job.jd_parsed and not job.partial else None
    source = "ai" if parsed else "keywords"
    good: list[tuple[str, str]] = []  # (kind, text)
    bad: list[tuple[str, str]] = []
    filters: list[str] = []
    text = f"{job.title}\n{job.jd_text or ''}"

    # --- hard filters (MATCH-3) -----------------------------------------------------------
    if normalize_company(company.name) in p.excluded_companies:
        filters.append(f"{company.name} is on your excluded companies list")
    for word in p.exclude:
        if _kw_hit(word, text):
            filters.append(f"Mentions “{word}”, which is on your exclude list")
            break

    mode = (parsed or {}).get("work_mode") or job.work_mode or ""
    location = job.location or (parsed or {}).get("location") or ""
    place_text = _place(location)
    is_remote = mode == "remote" or (
        place_text in _REMOTE_PLACES or (place_text.startswith("remote") and not mode)
    )
    place_pts = W_PLACE * 0.6
    if p.work_modes and mode and mode not in p.work_modes:
        shown = {"onsite": "on-site"}.get(mode, mode)
        filters.append(f"It's {shown}; you want {', '.join(p.work_modes)}")
    elif is_remote:
        if p.remote_ok:
            place_pts = W_PLACE
            good.append(("place", "Remote"))
        else:
            filters.append("It's remote, which isn't one of your work modes")
    elif p.places and place_text:
        hit = next((pl for pl in p.places if re.search(rf"\b{re.escape(pl)}\b", place_text)), None)
        if hit is None:
            hit = next(
                (
                    pl
                    for pl in p.places
                    if any(re.search(rf"\b{c}\b", place_text) for c in _COUNTRY_CITIES.get(pl, ()))
                ),
                None,
            )
        if hit:
            place_pts = W_PLACE
            good.append(("place", f"In {location}"))
        else:
            filters.append(f"Location {location} isn't one of your locations")
    elif not p.places:
        place_pts = W_PLACE

    lo, hi = (
        ((parsed or {}).get("years_min"), (parsed or {}).get("years_max"))
        if parsed
        else years_from_text(job.jd_text)
    )
    if job.partial and lo is None and hi is None:
        lo, hi = years_from_card(job.jd_text)
    asked = _fmt_years(lo, hi)
    exp_pts = W_EXP * 2 / 3
    title_words = set(normalize_title(job.title).split())
    senior_title = bool(title_words & _SENIOR_WORDS)
    if lo is not None and p.exp_max is not None and lo > p.exp_max + 1:
        filters.append(f"Asks for {asked}; your band is {_band(p)}")
    elif hi is not None and p.exp_min is not None and hi < p.exp_min - 1:
        filters.append(f"Asks for {asked}; your band is {_band(p)}")
    elif lo is not None or hi is not None:
        within = (p.exp_max is None or (lo or 0) <= p.exp_max) and (
            p.exp_min is None or hi is None or hi >= p.exp_min
        )
        if within:
            exp_pts = W_EXP
            good.append(("experience", f"Asks for {asked}, within your band"))
        else:
            exp_pts = W_EXP / 3
            bad.append(("experience", f"Asks for {asked}, a little outside your band ({_band(p)})"))
    too_senior = senior_title and p.exp_max is not None and p.exp_max < 4
    if too_senior:
        if lo is None and hi is None:
            exp_pts = 0
            bad.append(("experience", f"The title reads senior; your band is {_band(p)}"))
        elif exp_pts == W_EXP:
            exp_pts = W_EXP * 2 / 3
            bad.append(("experience", "The title reads senior"))

    # --- title ------------------------------------------------------------------------------
    if not p.roles:
        title_pts = W_TITLE * 0.6
    else:
        full = next((shown for shown, words in p.roles if words <= title_words), None)
        if full:
            title_pts = W_TITLE
            good.append(("title", f"Title matches {full}"))
        else:
            near = next(
                (shown for shown, words in p.roles if (words - _GENERIC_TITLE_WORDS) & title_words),
                None,
            )
            if near:
                title_pts = W_TITLE * 0.4
                bad.append(("title", f"Title is close to {near}, not an exact match"))
            else:
                title_pts = 0
                bad.append(("title", "Title doesn't match your target roles"))

    # --- skills -----------------------------------------------------------------------------
    if not p.skills:
        skill_pts = W_SKILLS / 2
        bad.append(("skills", "Add tech stacks in Preferences to score skills"))
    elif parsed and (parsed.get("required_skills") or parsed.get("nice_to_have_skills")):
        req = parsed.get("required_skills") or []
        nice = parsed.get("nice_to_have_skills") or []
        req_have = [s for s in req if sk.covers(s, p.skills)]
        req_miss = [s for s in req if not sk.covers(s, p.skills)]
        nice_have = [s for s in nice if sk.covers(s, p.skills)]
        if req:
            req_share = len(req_have) / len(req)
            nice_share = len(nice_have) / len(nice) if nice else req_share
            skill_pts = W_SKILLS * (0.8 * req_share + 0.2 * nice_share)
            if req_have:
                have = f"Has {len(req_have)} of {len(req)} required skills: {_list(req_have)}"
                good.append(("skills", have))
            if req_miss:
                bad.append(("skills", f"Missing required: {_list(req_miss, 4)}"))
        else:
            skill_pts = W_SKILLS * (0.5 + 0.5 * len(nice_have) / len(nice))
        if nice_have:
            good.append(("skills", f"Nice to have that you know: {_list(nice_have, 4)}"))
    else:
        found = sk.find_in_text(p.skills, text)
        # A senior title gets no benefit of the doubt when you're early in your career.
        unknown = job.partial and not too_senior
        if unknown:
            extra = KEYWORD_SKILL_CAP - SNIPPET_SKILL_SHARE
            skill_pts = W_SKILLS * (SNIPPET_SKILL_SHARE + extra * min(1.0, len(found) / 4))
        else:
            skill_pts = W_SKILLS * KEYWORD_SKILL_CAP * min(1.0, len(found) / 4)
        if found:
            good.append(("skills", f"Mentions your skills: {_list(found)}"))
        elif unknown:
            pass  # the snippet reason below says why
        else:
            bad.append(("skills", "Mentions none of your skills"))

    # --- include keywords -----------------------------------------------------------------
    if not p.include:
        kw_pts = W_KEYWORDS / 2
    else:
        hits = [k for k in p.include if _kw_hit(k, text)]
        kw_pts = W_KEYWORDS if hits else 0
        if hits:
            good.append(("keywords", f"Mentions {_list(hits, 3)}"))

    score = round(title_pts + skill_pts + exp_pts + place_pts + kw_pts)
    score = max(0, min(100, score))
    if job.partial:
        bad.append(
            ("snippet", "Scored from a short snippet, so the skills it asks for aren't known")
        )
    reasons = [{"good": False, "text": f, "kind": "filter", "filter": True} for f in filters]
    for ok, items in ((True, good), (False, bad)):
        for kind, t in sorted(items, key=lambda kt: _ORDER.index(kt[0])):
            reasons.append({"good": ok, "text": t, "kind": kind})
    return Result(score=score, reasons=reasons, filtered=bool(filters), source=source)
