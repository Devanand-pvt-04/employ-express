"""How well a job title fits the user's target roles."""

import re

from app.discovery.text import fold, normalize_title
from app.matching import skills as sk

# One spelling for matching only (dedupe keeps the posting's own words).
_PHRASES = [
    (r"\bmember of technical staff\b", "software engineer"),
    (r"\b(?:smts|lmts|pmts)\b", "senior software engineer"),
    (r"\b(?:amts|mts)\b", "software engineer"),
    (r"\bfull ?stack\b", "fullstack"),
    (r"\bfront ?end\b", "frontend"),
    (r"\bback ?end\b", "backend"),
    (r"\b(?:developer|programmer|coder|engineering)\b", "engineer"),
    (r"\bdevelopment (?=engineer\b)", ""),
]
SENIOR_WORDS = {
    "senior", "staff", "principal", "lead", "architect", "manager", "director", "head", "vp",
}  # fmt: skip
_SENIOR_LEVEL = re.compile(r"\bengineer (?:[a-z]+ ){0,2}?(?:iii|iv|v|[3-9])\b")
_INTERN = {"intern", "internship", "trainee", "apprentice"}
# Title words too common to say anything on their own.
GENERIC = {
    "engineer", "software", "senior", "junior", "lead", "staff", "principal", "i", "ii", "iii",
    "iv", "associate", "and", "of", "the", "a", "development", "intern", "specialist",
    "consultant", "member", "technical", "team",
}  # fmt: skip
# Words that make it another kind of job, whatever else the title says: a "Software Sales
# Engineer" sells. They don't count when a target role has them too. Except for testing, only
# the job itself is looked at, not the team after a comma or dash ("Engineer - Support Tools").
_TESTING = {"test", "testing", "tester", "qa", "sdet"}
_OTHER_JOB = {
    "sales", "presales", "support", "marketing", "recruiter", "trainer", "instructor", "teacher",
    "manager",
}  # fmt: skip
_BUILDS_SOFTWARE = {"software", "backend", "frontend", "fullstack", "web", "mobile", "application"}

# What each kind of fit is worth in the score. Below NEAR it isn't the user's kind of job.
EXACT, SKILL, NEAR, OTHER = 1.0, 0.9, 0.7, 0.0


def canonical(title: str) -> str:
    text = normalize_title(title)
    for pattern, to in _PHRASES:
        text = re.sub(pattern, to, text)
    return " ".join(text.split())


def words(title: str) -> set[str]:
    return set(canonical(title).split())


def is_senior(title: str) -> bool:
    text = canonical(title)
    return bool(set(text.split()) & SENIOR_WORDS or _SENIOR_LEVEL.search(text))


def is_intern(title: str) -> bool:
    return bool(set(fold(title).split()) & _INTERN)


def _other_job(title: str) -> set[str]:
    head = re.split(r"\s[-–—|]\s|[,:|]", title.strip())[0]
    return words(title) & _TESTING | words(head) & _OTHER_JOB


def fit(
    roles: list[tuple[str, set[str]]], skills: dict[str, str], title: str
) -> tuple[float, bool, str]:
    """(what the title is worth, whether that's good news, the reason)."""
    have, other = words(title), _other_job(title)
    exact = [(shown, role) for shown, role in roles if role <= have]
    for shown, role in exact:
        if not other - role:
            return EXACT, True, f"Title matches {shown}"
    if exact:
        kind = min(other - exact[0][1])
        return OTHER, False, f"Title has {exact[0][0]}, but it's a “{kind}” role"
    if not other:
        if "engineer" in have and any(role & _BUILDS_SOFTWARE for _, role in roles):
            if named := sk.find_in_text(skills, title):
                return SKILL, True, f"Title names your skill {named[0]}"
        for shown, role in roles:
            if (role - GENERIC) & have:
                return NEAR, False, f"Title is close to {shown}, not an exact match"
    return 0.0, False, "Title doesn't match your target roles"
