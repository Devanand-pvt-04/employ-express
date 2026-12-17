"""Reading a LinkedIn profile the user uploaded (COACH-1): the "Save to PDF" file from the
profile page, or the data export ZIP (Settings, Data privacy, Get a copy of your data).

The app never visits LinkedIn. Everything here works on the file, in memory.
"""

import csv
import io
import re
import zipfile

from pydantic import ValidationError

from app.llm import LLMConfig, LLMError, chat_json
from app.resume_text import MAX_BYTES, UnreadableFile, extract_text
from app.schemas import LinkedInPosition, LinkedInProfile, is_present, normalize_date

# --- the data export ---------------------------------------------------------------------------


def _csv(z: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    """Rows of one CSV in the export, keyed by lowercased header. LinkedIn puts notes above
    the header in some files, so the header is the first line that has the expected column."""
    member = next((n for n in z.namelist() if n.rsplit("/", 1)[-1].lower() == name), None)
    if member is None:
        return []
    raw = z.read(member)[:MAX_BYTES].decode("utf-8-sig", errors="replace")
    lines = raw.splitlines()
    start = 0
    for i, line in enumerate(lines[:10]):
        if "," in line and not line.lower().startswith("notes"):
            start = i
            break
    reader = csv.DictReader(io.StringIO("\n".join(lines[start:])))
    rows = []
    for row in reader:
        rows.append({(k or "").strip().lower(): (v or "").strip() for k, v in row.items()})
    return rows


def _get(row: dict[str, str], *names: str) -> str:
    for n in names:
        if row.get(n):
            return row[n]
    return ""


def read_export(data: bytes) -> LinkedInProfile:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise UnreadableFile("This ZIP couldn't be opened. Download the export again.") from exc
    with z:
        profile = (_csv(z, "profile.csv") or [{}])[0]
        positions = _csv(z, "positions.csv")
        skills = _csv(z, "skills.csv")
        education = _csv(z, "education.csv")
        certs = _csv(z, "certifications.csv")
    if not (profile or positions or skills):
        raise UnreadableFile(
            "This ZIP has no Profile.csv or Positions.csv. Ask LinkedIn for the full archive, or "
            "upload the profile PDF instead."
        )
    name = " ".join(x for x in (_get(profile, "first name"), _get(profile, "last name")) if x)
    out = LinkedInProfile(
        source="export",
        name=name,
        headline=_get(profile, "headline"),
        about=_get(profile, "summary", "about"),
        location=_get(profile, "geo location", "location"),
        skills=[_get(r, "name", "skill") for r in skills if _get(r, "name", "skill")],
    )
    for r in positions:
        end = _get(r, "finished on", "end date")
        out.positions.append(
            LinkedInPosition(
                title=_get(r, "title"),
                company=_get(r, "company name", "company"),
                location=_get(r, "location"),
                start=normalize_date(_get(r, "started on", "start date")),
                end=normalize_date(end),
                current=not end or is_present(end),
                description=_get(r, "description"),
            )
        )
    for r in education:
        out.education.append(
            " · ".join(x for x in (_get(r, "degree name", "degree"), _get(r, "school name")) if x)
        )
    out.certifications = [
        _get(r, "name") for r in certs if _get(r, "name")
    ]  # fmt: skip
    out.education = [e for e in out.education if e]
    return out


# --- the profile PDF ---------------------------------------------------------------------------

SYSTEM = """You read the text of a LinkedIn profile saved as PDF. The left column (Contact,
Top Skills, Languages, Certifications) is often printed first, then the name, headline,
location, Summary, Experience and Education.
Use only what the text says. Keep the person's own wording. Dates as "YYYY-MM" (or "YYYY").
A position that is ongoing ("Present") has end "" and current true. Several positions can sit
under one company name with a total duration line; give each its own entry with that company.
Answer with one JSON object and nothing else:
{"name": "", "headline": "", "location": "", "about": "", "top_skills": [],
 "positions": [{"title": "", "company": "", "location": "", "start": "", "end": "",
   "current": false, "description": ""}],
 "education": ["Degree · School"], "certifications": []}"""

HEADERS = {
    "contact", "top skills", "languages", "certifications", "honors-awards", "publications",
    "summary", "experience", "education", "patents", "projects", "volunteer experience",
}  # fmt: skip
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
DATES = re.compile(
    rf"^({_MONTH}\s+\d{{4}}|\d{{4}})\s*[-–]\s*({_MONTH}\s+\d{{4}}|\d{{4}}|present)"
    r"(?:\s*\(.*\))?$",
    re.I,
)
DURATION = re.compile(r"^\d+\s+(?:years?|months?)(?:\s+\d+\s+months?)?$", re.I)
PAGE = re.compile(r"^page \d+ of \d+$", re.I)


def _looks_like_place(line: str) -> bool:
    return bool(
        re.search(r",\s*\w", line) and len(line) < 80 and not re.search(r"[.:;]$", line)
    ) or line.lower() in ("remote", "india")


def parse_pdf_text(text: str) -> LinkedInProfile:
    """A best-effort reading of the PDF's layout, for when no AI model is set up."""
    lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln and not PAGE.match(ln)]
    order: list[tuple[str, int]] = [
        (ln.lower(), i) for i, ln in enumerate(lines) if ln.lower() in HEADERS
    ]
    out = LinkedInProfile(source="pdf")
    # Name, headline and location sit just before Summary (or Experience), after the side
    # column's sections.
    main = next((i for name, i in order if name in ("summary", "experience")), None)
    side_end = len(lines)
    if main is not None:
        before = lines[max(0, main - 4) : main]
        used = 0
        if before and _looks_like_place(before[-1]):
            out.location = before.pop()
            used += 1
        if len(before) >= 2:
            out.name, out.headline = before[-2], before[-1]
            used += 2
            # a headline that wrapped onto two lines
            if len(before) >= 3 and len(before[-3].split()) <= 4 and "|" in before[-1]:
                out.name, out.headline = before[-3], f"{before[-2]} {before[-1]}"
                used += 1
        side_end = main - used
    sections: dict[str, list[str]] = {}
    for n, (name, i) in enumerate(order):
        end = order[n + 1][1] if n + 1 < len(order) else len(lines)
        if main is not None and i < main:
            end = min(end, side_end)
        sections.setdefault(name, lines[i + 1 : end])
    out.about = " ".join(sections.get("summary", []))
    out.skills = list(sections.get("top skills", []))
    out.top_skills = list(out.skills)
    out.certifications = list(sections.get("certifications", []))

    exp = sections.get("experience", [])
    company = ""
    starts = [i for i, ln in enumerate(exp) if DATES.match(ln)]
    for n, i in enumerate(starts):
        title = exp[i - 1] if i >= 1 else ""
        prev = exp[i - 2] if i >= 2 else ""
        if DURATION.match(prev) and i >= 3:
            company = exp[i - 3]
        elif prev and not (n > 0 and _looks_like_place(prev) and company):
            company = prev
        m = DATES.match(exp[i])
        end_raw = m.group(2) if m else ""
        j = i + 1
        location = ""
        if j < len(exp) and _looks_like_place(exp[j]):
            location = exp[j]
            j += 1
        stop = starts[n + 1] - 2 if n + 1 < len(starts) else len(exp)
        if n + 1 < len(starts) and stop > 0 and DURATION.match(exp[stop - 1] if stop >= 1 else ""):
            stop -= 2
        out.positions.append(
            LinkedInPosition(
                title=title,
                company=company,
                location=location,
                start=normalize_date(m.group(1) if m else ""),
                end="" if is_present(end_raw) else normalize_date(end_raw),
                current=is_present(end_raw),
                description=" ".join(exp[j : max(j, stop)]),
            )
        )
    edu = sections.get("education", [])
    out.education = [
        f"{edu[k + 1]} · {edu[k]}" if k + 1 < len(edu) else edu[k] for k in range(0, len(edu), 2)
    ]
    return out


def parse_pdf_ai(text: str, conf: LLMConfig, timeout: float) -> LinkedInProfile:
    data = chat_json(conf, SYSTEM, "Profile text:\n\n" + text, timeout=timeout)
    positions = []
    for p in data.get("positions") or []:
        if not isinstance(p, dict):
            continue
        end = str(p.get("end") or "")
        try:
            positions.append(
                LinkedInPosition(
                    title=str(p.get("title") or ""),
                    company=str(p.get("company") or ""),
                    location=str(p.get("location") or ""),
                    start=normalize_date(str(p.get("start") or "")),
                    end="" if is_present(end) else normalize_date(end),
                    current=bool(p.get("current")) or is_present(end),
                    description=str(p.get("description") or ""),
                )
            )
        except ValidationError:
            continue
    strings = lambda v: [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else []  # noqa: E731
    try:
        return LinkedInProfile(
            source="pdf",
            name=str(data.get("name") or ""),
            headline=str(data.get("headline") or ""),
            location=str(data.get("location") or ""),
            about=str(data.get("about") or ""),
            skills=strings(data.get("top_skills")),
            top_skills=strings(data.get("top_skills")),
            positions=positions,
            education=strings(data.get("education")),
            certifications=strings(data.get("certifications")),
        )
    except ValidationError as exc:
        raise LLMError("The AI model's reading of the profile wasn't usable.") from exc


def read_upload(
    filename: str, data: bytes, conf: LLMConfig | None, timeout: float
) -> tuple[LinkedInProfile, list[str]]:
    """The profile in an uploaded file, and notes on how it was read. Raises UnreadableFile."""
    if len(data) > MAX_BYTES:
        raise UnreadableFile("That file is over 5 MB.")
    notes: list[str] = []
    if (
        filename.lower().endswith(".zip")
        or data[:2] == b"PK"
        and not filename.lower().endswith(".docx")
    ):
        return read_export(data), notes
    if not (filename.lower().endswith(".pdf") or data[:4] == b"%PDF"):
        raise UnreadableFile("Upload the profile PDF or the data export ZIP.")
    text = extract_text(filename, data)
    if "linkedin" not in text.lower() and "experience" not in text.lower():
        notes.append("This doesn't look like a LinkedIn profile PDF; the audit may be off.")
    if conf is not None:
        try:
            profile = parse_pdf_ai(text, conf, timeout)
            if profile.positions or profile.headline:
                return profile, notes
        except LLMError as exc:
            notes.append(f"The AI model couldn't read it ({exc}) A simpler reader was used.")
    profile = parse_pdf_text(text)
    if conf is None:
        notes.append(
            "Read without an AI model. Check the profile below; a model on the Setup screen "
            "reads PDFs more reliably."
        )
    return profile, notes
