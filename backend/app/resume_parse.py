"""Turn resume text into draft facts for the user to review (FB-1).

The AI model does the parsing when one is set up. Without one, or when it fails, a simple
section-based parser gives a rougher draft. Either way nothing is saved until the user
approves it, and numbers that aren't in the source text are flagged.
"""

import re

from pydantic import ValidationError

from app.llm import LLMConfig, LLMError, chat_json
from app.schemas import ContactIn, FactDraft, normalize_date

SYSTEM = """You turn a resume or LinkedIn profile into structured JSON facts.
Rules:
- Use only what the text says. Never invent, embellish, merge or guess facts, numbers, skills,
  dates or employers. Keep the person's own wording for bullets; only fix line breaks.
- Dates as "YYYY-MM" (or "YYYY" if only the year is given). Ongoing roles: end "", current true.
- metrics: short phrases with the numbers exactly as written ("reduced latency by 40%").
- tags: skills or tools named in that item.
- Each job is one "role" fact (title = job title, org = company) with its bullets as
  "achievement" children. Each project is a "project" fact with bullets as children.
- Skills become "skill" facts: one per group, title = group name (or "Skills"), tags = skills.
- Degrees are "education" facts (title = degree, org = institution, text = grade if given).
- Profile URLs (LinkedIn, GitHub, portfolio) are "link" facts with title = site name.
- Certifications are "certification" facts (title = name, org = issuer).
Answer with one JSON object and nothing else:
{"contact": {"full_name": "", "headline": "", "email": "", "phone": "", "location": "",
  "summary": ""},
 "facts": [{"kind": "role", "title": "", "org": "", "location": "", "start": "", "end": "",
  "current": false, "text": "", "metrics": [], "url": "", "tags": [],
  "children": [{"kind": "achievement", "text": "", "metrics": [], "tags": []}]}]}"""

NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in NUMBER.findall(text)}


def untraced_numbers(draft: FactDraft, source_numbers: set[str]) -> list[str]:
    """Numbers in a draft (outside its dates) that the source text doesn't contain."""
    text = " ".join([draft.title, draft.org, draft.text, *draft.metrics, *draft.tags])
    return sorted(n for n in _numbers(text) if n not in source_numbers)


def _drafts(raw: list, warnings: list[str], depth: int = 0) -> list[FactDraft]:
    out: list[FactDraft] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        item = {k: v for k, v in item.items() if v is not None}
        children = _drafts(item.pop("children", []), warnings, depth + 1) if depth == 0 else []
        if depth > 0:
            item["kind"] = "achievement"
        for key in ("metrics", "tags"):
            if isinstance(item.get(key), str):
                item[key] = [item[key]]
        for key in ("start", "end"):
            item[key] = str(item.get(key, ""))
        try:
            draft = FactDraft(**item)
        except ValidationError:
            label = item.get("title") or item.get("text") or item.get("kind") or "an item"
            warnings.append(f"Skipped {str(label)[:60]!r}: it didn't look like a fact.")
            continue
        if draft.kind in ("role", "project"):
            draft.children = children
        out.append(draft)
    return out


def _flag_numbers(facts: list[FactDraft], source: str, warnings: list[str]) -> None:
    known = _numbers(source)
    for f in facts:
        for d in [f, *f.children]:
            if bad := untraced_numbers(d, known):
                label = d.title or d.text[:50]
                warnings.append(
                    f"{label!r} has numbers not in your file ({', '.join(bad)}). Check them."
                )


def parse_with_ai(text: str, conf: LLMConfig, timeout: float = 90.0, client=None):
    data = chat_json(conf, SYSTEM, "Resume text:\n\n" + text, timeout=timeout, client=client)
    warnings: list[str] = []
    contact_raw = data.get("contact") if isinstance(data.get("contact"), dict) else {}
    contact_raw = {k: str(v or "") for k, v in contact_raw.items() if k in ContactIn.model_fields}
    try:
        contact = ContactIn(**contact_raw)
    except ValidationError:
        contact = ContactIn()
    facts = _drafts(data.get("facts", []), warnings)
    if not facts:
        raise LLMError("The AI model found no facts in this file.")
    _flag_numbers(facts, text, warnings)
    return contact, facts, warnings


# --- fallback: section-based parser -----------------------------------------------

SECTIONS = {
    "role": r"(work |professional )?experience|employment( history)?|work history|internships?",
    "project": r"(personal |academic |key )?projects",
    "skill": r"(technical |core )?skills|technologies|tech stack|skills (&|and) tools",
    "education": r"education|academics?|qualifications?",
    "certification": r"certifications?|licenses?( (&|and) certifications)?|courses",
    "summary": r"summary|profile|about( me)?|objective|professional summary",
    "achievement": r"achievements|awards|honou?rs|accomplishments",
}
HEADING = re.compile(
    r"^\s*(" + "|".join(f"(?P<{k}>{v})" for k, v in SECTIONS.items()) + r")\s*:?\s*$", re.I
)
BULLET = re.compile(r"^\s*[•●▪◦\-\*–·]\s*")
DATE = r"(?:[A-Za-z]{3,9}\.?\s*'?\d{2,4}|\d{1,2}/\d{4}|\d{4})"
RANGE = re.compile(
    rf"({DATE})\s*(?:-|–|—|to)\s*({DATE}|present|current|now|till date|ongoing)", re.I
)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?:\+?\d{1,3}[\s-]?)?(?:\d[\s-]?){9,11}\d")
URL = re.compile(r"(?:https?://|www\.)\S+|(?:linkedin\.com|github\.com)/\S+", re.I)


def _site(url: str) -> str:
    u = url.lower()
    for key, name in (("linkedin", "LinkedIn"), ("github", "GitHub"), ("gitlab", "GitLab")):
        if key in u:
            return name
    return "Website"


def _header_fact(kind: str, lines: list[str]) -> FactDraft | None:
    joined = " | ".join(lines)
    start = end = ""
    current = False
    if m := RANGE.search(joined):
        start = normalize_date(m[1])
        current = m[2].strip().lower() in {"present", "current", "now", "till date", "ongoing"}
        end = "" if current else normalize_date(m[2])
        joined = (joined[: m.start()] + joined[m.end() :]).strip(" |,-–")
    elif m := re.search(rf"[|,]\s*({DATE})\s*$", joined):  # a lone date, e.g. "Project | 2026"
        start = normalize_date(m[1])
        joined = joined[: m.start()].strip(" |,-–")
    parts = [p.strip(" ,-–|") for p in re.split(r"\s*\|\s*|\s+at\s+|\s+@\s+", joined) if p.strip()]
    parts = [p for p in parts if p]
    if not parts:
        return None
    try:
        return FactDraft(
            kind=kind,
            title=parts[0][:300],
            org=(parts[1] if len(parts) > 1 else "")[:200],
            location=(parts[2] if len(parts) > 2 else "")[:120],
            start=start,
            end=end,
            current=current,
        )
    except ValidationError:
        return None


def _block_facts(kind: str, lines: list[str]) -> list[FactDraft]:
    """Experience or projects: plain lines start an entry, bullet lines are its achievements."""
    facts: list[FactDraft] = []
    header: list[str] = []
    current: FactDraft | None = None
    for line in lines:
        if BULLET.match(line):
            if header:
                current = _header_fact(kind, header)
                header = []
                if current:
                    facts.append(current)
            text = BULLET.sub("", line).strip()
            if current and text:
                current.children.append(FactDraft(kind="achievement", text=text))
        elif current and current.children and line[:1].islower():
            current.children[-1].text += " " + line.strip()  # wrapped bullet
        else:
            header.append(line.strip())
    if header and (f := _header_fact(kind, header)):
        facts.append(f)
    return facts


def parse_simple(text: str) -> tuple[ContactIn, list[FactDraft], list[str]]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    sections: dict[str, list[str]] = {"top": []}
    key = "top"
    for line in lines:
        if (m := HEADING.match(line)) and len(line) < 50:
            key = next(k for k, v in m.groupdict().items() if v and k in SECTIONS)
            sections.setdefault(key, [])
        else:
            sections.setdefault(key, []).append(line)

    contact = ContactIn(
        full_name=next((ln.strip() for ln in sections["top"][:3] if not EMAIL.search(ln)), "")[
            :120
        ],
        email=(m[0] if (m := EMAIL.search(text)) else ""),
        phone=(m[0].strip() if (m := PHONE.search(text)) else "")[:40],
        summary=" ".join(sections.get("summary", []))[:3000],
    )
    facts: list[FactDraft] = []
    for kind in ("role", "project"):
        facts += _block_facts(kind, sections.get(kind, []))
    for line in sections.get("skill", []):
        line = BULLET.sub("", line)
        title, _, rest = line.partition(":") if ":" in line else ("Skills", "", line)
        tags = [t.strip() for t in re.split(r"[,;|/]", rest) if t.strip()]
        if tags:
            facts.append(FactDraft(kind="skill", title=title.strip()[:300], tags=tags))
    for kind in ("education", "certification", "achievement"):
        for line in sections.get(kind, []):
            if kind == "achievement":
                facts.append(FactDraft(kind=kind, text=BULLET.sub("", line).strip()))
            elif f := _header_fact(kind, [BULLET.sub("", line)]):
                facts.append(f)
    seen: set[str] = set()
    for url in URL.findall(text):
        url = url.rstrip(".,;)")
        if url.lower() not in seen and "@" not in url:
            seen.add(url.lower())
            full = url if url.startswith("http") else "https://" + url
            facts.append(FactDraft(kind="link", title=_site(url), url=full[:500]))
    warnings = ["Read without the AI model, so the draft is rough. Check each item before saving."]
    return contact, facts, warnings


def parse_resume(text: str, conf: LLMConfig | None, timeout: float = 90.0, client=None):
    """Return (contact, facts, warnings, used_ai)."""
    if conf is not None:
        try:
            contact, facts, warnings = parse_with_ai(text, conf, timeout, client)
            return contact, facts, warnings, True
        except LLMError as exc:
            contact, facts, _ = parse_simple(text)
            note = f"{exc} Used the simple reader instead, so check each item before saving."
            return contact, facts, [note], False
    contact, facts, _ = parse_simple(text)
    warnings = [
        "No AI model is set up (Setup screen), so the simple reader was used. The draft is "
        "rough: check each item before saving."
    ]
    return contact, facts, warnings, False
