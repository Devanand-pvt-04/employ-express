"""Reading a job description into structured fields with the AI model (MATCH-1).

A job is shared by everyone whose inbox holds it, so each description is read once, not once per
user. The result is kept on the job with a hash of the text it was read from, and read again
only when the description changes.
"""

import re
from collections.abc import Callable

from app.discovery.text import clip, content_hash
from app.models import Job

VERSION = 2  # 2 added core_skills and students_only, which the score needs
MAX_JD_CHARS = 6000  # about 1,500 tokens: keeps one reading well under Groq's per-minute limit
MIN_JD_CHARS = 200  # shorter than this (an alert snippet) isn't worth a call

SYSTEM = (
    "You extract facts from a job description for a job seeker's matching tool. Use only what "
    "the text states; use null or an empty value when it doesn't say. Answer with JSON only, "
    "exactly these keys:\n"
    '{"required_skills": [], "core_skills": [], "nice_to_have_skills": [], '
    '"students_only": false, "years_min": null, "years_max": null, '
    '"location": "", "work_mode": "", "salary": null, "seniority": ""}\n'
    "- Skills: short standard names of languages, frameworks, databases, cloud services, tools "
    'and engineering practices (for example "Python", "PostgreSQL", "AWS", "Docker", '
    '"REST APIs", "System design"). No soft skills, no degrees. At most 15 required and 10 nice '
    "to have. Skills under headings such as 'good to have', 'bonus' or 'preferred' are nice to "
    "have.\n"
    "- core_skills: the 1 to 4 entries of required_skills the job is really about, copied "
    "exactly: its main language, framework, platform or specialism, which someone must know to "
    'do the work (for example "Java" and "Spring Boot", or "SAP ABAP", or "Machine learning"). '
    "Never supporting skills such as Git, Agile, SQL beside a main language, or general "
    "programming concepts. Empty when the text names none.\n"
    "- students_only: true only when applicants must be enrolled in a college or university now, "
    "or go back to it afterwards. False for jobs open to graduates.\n"
    '- When any one of several will do ("Java, Python or Go"), give them as one entry: '
    '"Java / Python / Go".\n'
    "- years_min / years_max: the years of work experience asked for, as numbers "
    '("3+ years" is 3 and null).\n'
    "- location: the city or cities, or Remote, as written. work_mode: remote, hybrid, onsite "
    "or empty.\n"
    '- salary: {"min": number, "max": number, "currency": "INR", "period": "year"} when a pay '
    "range is shown (period year, month or hour), else null.\n"
    "- seniority: intern, entry, mid, senior, lead or empty."
)


def text_hash(job: Job) -> str:
    return content_hash(job.title, job.jd_text)[:16]


def needs_parse(job: Job) -> bool:
    """A full description that hasn't been read, or changed since it was."""
    if job.closed_at is not None or len((job.jd_text or "").strip()) < MIN_JD_CHARS:
        return False
    if job.partial:
        return False
    parsed = job.jd_parsed or {}
    return parsed.get("v") != VERSION or parsed.get("hash") != text_hash(job)


def _skills(value, limit: int) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in value if isinstance(value, list) else []:
        name = clip(re.sub(r"\s+", " ", str(item or "")), 60)
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out[:limit]


def _years(value) -> float | None:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if 0 <= n <= 40 else None


def _salary(value) -> dict | None:
    if not isinstance(value, dict):
        return None
    lo, hi = value.get("min"), value.get("max")
    try:
        lo = float(lo) if lo not in (None, "") else None
        hi = float(hi) if hi not in (None, "") else None
    except (TypeError, ValueError):
        return None
    if lo is None and hi is None:
        return None
    period = str(value.get("period") or "").lower()
    return {
        "min": lo,
        "max": hi,
        "currency": clip(str(value.get("currency") or ""), 8).upper(),
        "period": period if period in ("year", "month", "hour") else "",
    }


def _core(value, required: list[str]) -> list[str]:
    """The core skills, spelled as in the required ones. One the model left out of the required
    list is kept: it's required all the same."""
    spelled = {r.lower(): r for r in required}
    return [spelled.get(c.lower(), c) for c in _skills(value, 4)]


def clean(data: dict) -> dict:
    """The model's answer, with every field checked and trimmed."""
    mode = str(data.get("work_mode") or "").lower().replace("-", "").replace(" ", "")
    mode = {"onsite": "onsite", "office": "onsite", "remote": "remote", "hybrid": "hybrid"}.get(
        mode, ""
    )
    seniority = str(data.get("seniority") or "").lower()
    lo, hi = _years(data.get("years_min")), _years(data.get("years_max"))
    if lo is not None and hi is not None and hi < lo:
        lo, hi = hi, lo
    required = _skills(data.get("required_skills"), 15)
    core = _core(data.get("core_skills"), required)
    return {
        "required_skills": [c for c in core if c not in required] + required,
        "core_skills": core,
        "nice_to_have_skills": _skills(data.get("nice_to_have_skills"), 10),
        "students_only": data.get("students_only") is True,
        "years_min": lo,
        "years_max": hi,
        "location": clip(str(data.get("location") or ""), 200),
        "work_mode": mode,
        "salary": _salary(data.get("salary")),
        "seniority": seniority if seniority in ("intern", "entry", "mid", "senior", "lead") else "",
    }


def parse_job(job: Job, company_name: str, ask: Callable[[str, str], dict]) -> dict:
    """Read one job with the model and store the result on it. Raises llm.LLMError."""
    prompt = (
        f"Title: {job.title}\nCompany: {company_name}\nLocation: {job.location or 'not given'}"
        f"\n\n{clip(job.jd_text, MAX_JD_CHARS)}"
    )
    parsed = clean(ask(SYSTEM, prompt))
    job.jd_parsed = {"v": VERSION, "hash": text_hash(job), **parsed}
    return job.jd_parsed
