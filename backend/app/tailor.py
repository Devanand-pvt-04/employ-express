"""A resume tailored to one job (TAIL-1 to TAIL-4).

1. Plain code picks and orders the facts: the bullets, projects and skills that match the job's
   terms come first, and weaker bullets of older roles are left out.
2. When an AI model is set up, it rewrites the chosen bullets (and the summary) in the job's
   terms, in one call.
3. Every rewrite goes through a check (TAIL-2): it may only use numbers, skills and technology
   names found in the facts it came from. A rewrite that fails keeps the user's own wording,
   and the reason is shown.
4. A keyword gap report sorts the job's terms into present, missing but true, and missing and
   untrue.

The result is a plan: fact ids plus the text chosen for each bullet. The browser shows it next
to the master resume and sends the approved plan back; the server checks it again before it is
rendered or saved, so nothing untraceable can be saved even by editing the request.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from app.discovery.text import clip
from app.matching import skills as sk
from app.models import Fact, Job, ResumeContact
from app.resume_parse import NUMBER
from app.resume_pdf import SECTION_ORDER, entry_data, header_data

VERSION = 1
MAX_BULLETS_FIRST = 6  # the most recent role or project keeps up to this many bullets
MAX_BULLETS_OTHER = 4
MAX_PROJECTS = 3
MAX_AI_BULLETS = 24  # bullets sent to the AI in one call
MAX_JD_CHARS = 4000
MAX_BULLET_CHARS = 300

# Words written in a way that marks a product or technology name: inner capitals (FastAPI,
# PostgreSQL), all capitals (AWS, SQL), or digits and symbols (S3, C++, Node.js). A rewrite may
# only use those that its source facts already use.
_TECHY = re.compile(
    r"(?<![\w.+#/])("
    r"[A-Za-z]*[a-z][A-Z][A-Za-z0-9]*"  # FastAPI, PostgreSQL, iOS, gRPC
    r"|[A-Z]{2,}[A-Za-z0-9]*s?"  # AWS, SQL, APIs
    r"|[A-Za-z]+[0-9][A-Za-z0-9]*"  # S3, EC2, Python3
    r"|[A-Za-z]+(?:\+\+|#)"  # C++, C#
    r"|[A-Za-z]+\.(?:js|ts|io|net)\b"  # Node.js
    r")(?![\w+#])"
)
# All-capital words that aren't names of anything.
_PLAIN_CAPS = {"I", "A", "OK", "AND", "OR", "THE", "TO", "IN", "ON", "OF"}


@dataclass
class Terms:
    """The job's skills and tools: canonical name -> weight, and the name to show."""

    weights: dict[str, float] = field(default_factory=dict)
    shown: dict[str, str] = field(default_factory=dict)

    def add(self, name: str, weight: float) -> None:
        c = sk.canon(name)
        if not c or len(c) > 60:
            return
        if weight > self.weights.get(c, 0):
            self.weights[c] = weight
        self.shown.setdefault(c, name.strip())


def user_skills(facts: list[Fact]) -> dict[str, str]:
    """Every skill the fact bank names (as tags or skill groups): canonical -> shown."""
    out: dict[str, str] = {}
    for f in facts:
        names = list(f.tags or [])
        if f.kind == "skill" and not f.tags and f.title:
            names.append(f.title)
        for n in names:
            c = sk.canon(n)
            if c and c not in out:
                out[c] = n.strip()
    return out


def job_terms(job: Job, have: dict[str, str]) -> Terms:
    """What the job asks for: the AI's reading when there is one, else skills found in the
    text. Skills of the user's that the text mentions are added either way."""
    terms = Terms()
    parsed = job.jd_parsed if job.jd_parsed and not job.partial else None
    text = f"{job.title}\n{job.jd_text or ''}"
    if parsed:
        for s in parsed.get("required_skills") or []:
            terms.add(s, 2.0)
        for s in parsed.get("nice_to_have_skills") or []:
            terms.add(s, 1.0)
    else:
        vocab = {c: c for c in sk.VOCABULARY}
        for c in sk.find_in_text(vocab, text):
            terms.add(c, 1.5)
    for c, shown in have.items():
        if c not in terms.weights and sk.in_text(c, text):
            terms.add(shown, 1.0)
    # Show names as the user writes them where they have the skill.
    for c in terms.shown:
        if c in have:
            terms.shown[c] = have[c]
    return terms


def _fact_text(f: Fact) -> str:
    return " ".join([f.title, f.org, f.text, *(f.metrics or []), *(f.tags or [])])


def relevance(text: str, terms: Terms) -> float:
    return sum(w for c, w in terms.weights.items() if sk.in_text(c, text))


# --- the guardrail (TAIL-2) --------------------------------------------------------------------


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in NUMBER.findall(text or "")}


def untraced(new: str, source_text: str, vocabulary: set[str]) -> list[str]:
    """What a generated text states that its sources don't: numbers, skills and technology
    names. Empty when every claim traces back."""
    problems: list[str] = []
    numbers = sorted(_numbers(new) - _numbers(source_text))
    problems += [f"the number {n}" for n in numbers]
    for c in sorted(vocabulary):
        if sk.in_text(c, new) and not sk.in_text(c, source_text):
            problems.append(f"the skill “{c}”")
    lower_source = source_text.lower()
    for word in dict.fromkeys(m.group(1) for m in _TECHY.finditer(new)):
        if word.upper() in _PLAIN_CAPS:
            continue
        stem = word[:-1] if word.endswith("s") and word[:-1].isupper() else word
        if stem.lower() not in lower_source and not any(
            p.startswith(f"the skill “{sk.canon(stem)}") for p in problems
        ):
            problems.append(f"“{word}”")
    return problems


def describe(problems: list[str]) -> str:
    shown = ", ".join(problems[:3]) + (
        f" and {len(problems) - 3} more" if len(problems) > 3 else ""
    )
    return f"Kept your wording: the rewrite added {shown}, which your fact bank doesn't say."


# --- the plan -----------------------------------------------------------------------------------


@dataclass
class Bank:
    """The user's facts, indexed."""

    facts: list[Fact]
    by_id: dict[int, Fact] = field(init=False)
    children: dict[int, list[Fact]] = field(init=False)
    skills: dict[str, str] = field(init=False)
    vocabulary: set[str] = field(init=False)

    def __post_init__(self) -> None:
        self.facts = sorted(self.facts, key=lambda f: (f.sort_order, f.id))
        self.by_id = {f.id: f for f in self.facts}
        self.children = {}
        for f in self.facts:
            if f.parent_id is not None:
                self.children.setdefault(f.parent_id, []).append(f)
        self.skills = user_skills(self.facts)
        self.vocabulary = set(sk.VOCABULARY) | set(self.skills)

    def top(self, in_resume: bool = True) -> list[Fact]:
        return [f for f in self.facts if f.parent_id is None and (f.in_resume or not in_resume)]

    def sources_text(self, ids: list[int], contact: ResumeContact | None = None) -> str:
        parts = [_fact_text(self.by_id[i]) for i in ids if i in self.by_id]
        if contact is not None:
            parts += [contact.summary or "", contact.headline or ""]
        return "\n".join(parts)


def _recency(f: Fact) -> tuple:
    return (f.current, f.end or f.start, f.start)


def make_plan(bank: Bank, contact: ResumeContact | None, terms: Terms) -> dict:
    """Pick and order the facts for this job (TAIL-1), keeping the user's wording."""
    items: list[dict] = []
    skills: list[dict] = []
    for kind, _title in SECTION_ORDER:
        tops = [f for f in bank.top() if f.kind == kind]
        if kind == "skill":
            groups = []
            for f in tops:
                if not f.tags:
                    continue
                tags = sorted(f.tags, key=lambda t: -relevance(t, terms))
                hits = sum(1 for t in f.tags if relevance(t, terms) > 0)
                groups.append((hits, f, tags))
            groups.sort(key=lambda g: -g[0])
            skills = [{"fact_id": f.id, "tags": tags} for _h, f, tags in groups]
            continue
        tops.sort(key=_recency, reverse=True)
        if kind == "project" and len(tops) > MAX_PROJECTS:
            scored = [
                (
                    relevance(
                        _fact_text(f)
                        + " "
                        + " ".join(map(_fact_text, bank.children.get(f.id, []))),
                        terms,
                    ),
                    i,
                    f,
                )
                for i, f in enumerate(tops)
            ]
            scored.sort(key=lambda t: (-t[0], t[1]))
            tops = [f for _r, _i, f in scored[:MAX_PROJECTS]]
        for n, f in enumerate(tops):
            kids = [c for c in bank.children.get(f.id, []) if c.in_resume]
            if kind in ("role", "project"):
                ranked = sorted(
                    enumerate(kids),
                    key=lambda t: (
                        -(relevance(_fact_text(t[1]), terms) + 0.5 * bool(t[1].metrics)),
                        t[0],
                    ),
                )
                cap = MAX_BULLETS_FIRST if n == 0 else MAX_BULLETS_OTHER
                kids = [c for _i, c in ranked[:cap]]
            items.append(
                {
                    "fact_id": f.id,
                    "bullets": [{"fact_id": c.id, "text": c.text or c.title} for c in kids],
                }
            )
    summary = (contact.summary if contact else "") or ""
    return {
        "v": VERSION,
        "summary": summary,
        "summary_fact_ids": [],
        "items": items,
        "skills": skills,
        "extra_skills": [],
    }


# --- AI rewrite --------------------------------------------------------------------------------

SYSTEM = """You tailor resume bullets to one job description. The resume must stay true.
Rules:
- Rewrite each bullet so it reads well for this job, using the job's words ONLY where the
  bullet's own facts (the bullet, its role or project, and their listed skills) support them.
- Never add numbers, skills, tools, technologies, employers, team sizes or results that the
  bullet's facts don't state. Don't merge bullets. If a bullet can't honestly be improved,
  return it unchanged.
- One sentence each, under 220 characters, starting with a strong past-tense verb (present
  tense for a current role is fine).
- summary: 2 or 3 sentences for this job, using only the facts given. List the ids of the facts
  it draws on in summary_fact_ids. Return "" if there's nothing true to say.
Answer with JSON only:
{"summary": "", "summary_fact_ids": [], "bullets": [{"id": 0, "text": ""}]}"""


def ai_prompt(
    bank: Bank, contact: ResumeContact | None, plan: dict, job: Job, company: str, terms: Terms
) -> str:
    lines = [
        f"Job: {job.title} at {company}",
        "Key skills: "
        + ", ".join(terms.shown[c] for c in sorted(terms.weights, key=lambda c: -terms.weights[c])),
        "",
        "Job description:",
        clip(job.jd_text or "", MAX_JD_CHARS),
        "",
        "My resume (ids in brackets):",
    ]
    count = 0
    for item in plan["items"]:
        f = bank.by_id[item["fact_id"]]
        if f.kind not in ("role", "project") or not item["bullets"]:
            continue
        head = f"{f.title}" + (f" at {f.org}" if f.org else "")
        if f.tags:
            head += f" (skills: {', '.join(f.tags)})"
        lines.append(f"[{f.id}] {f.kind}: {head}")
        for b in item["bullets"]:
            if count >= MAX_AI_BULLETS:
                break
            c = bank.by_id[b["fact_id"]]
            extra = []
            if c.metrics:
                extra.append("metrics: " + "; ".join(c.metrics))
            if c.tags:
                extra.append("skills: " + ", ".join(c.tags))
            lines.append(f"  [{c.id}] {b['text']}" + (f" ({' | '.join(extra)})" if extra else ""))
            count += 1
    skills = ", ".join(t for g in plan["skills"] for t in g["tags"])
    if skills:
        lines.append(f"Skills: {skills}")
    for f in bank.top():
        if f.kind in ("education", "certification"):
            lines.append(f"[{f.id}] {f.kind}: {f.title}" + (f", {f.org}" if f.org else ""))
    if contact and contact.summary:
        lines.append(f"Current summary: {contact.summary}")
    return "\n".join(lines)


@dataclass
class Rewrite:
    """What became of one bullet or the summary."""

    fact_id: int | None
    original: str
    text: str
    note: str = ""


def apply_ai(
    bank: Bank,
    contact: ResumeContact | None,
    plan: dict,
    answer: dict,
) -> list[Rewrite]:
    """Put the AI's rewrites into the plan where they pass the check; returns what happened
    to each bullet and the summary (summary last, fact_id None)."""
    proposed: dict[int, str] = {}
    for b in answer.get("bullets") or []:
        if isinstance(b, dict) and isinstance(b.get("id"), int) and isinstance(b.get("text"), str):
            proposed[b["id"]] = re.sub(r"\s+", " ", b["text"]).strip().lstrip("•-* ")
    out: list[Rewrite] = []
    for item in plan["items"]:
        parent = bank.by_id[item["fact_id"]]
        for b in item["bullets"]:
            original = b["text"]
            new = proposed.get(b["fact_id"])
            r = Rewrite(b["fact_id"], original, original)
            if new and new != original:
                problems = check_bullet(bank, parent.id, b["fact_id"], new)
                if problems:
                    r.note = problems
                else:
                    b["text"] = r.text = new
            out.append(r)
    # The summary
    original = plan["summary"]
    new = answer.get("summary")
    ids = [
        i for i in answer.get("summary_fact_ids") or [] if isinstance(i, int) and i in bank.by_id
    ]
    r = Rewrite(None, original, original)
    if isinstance(new, str) and (new := re.sub(r"\s+", " ", new).strip()) and new != original:
        problems = check_summary(bank, contact, ids, new)
        if problems:
            r.note = problems
        else:
            plan["summary"], plan["summary_fact_ids"], r.text = new, ids, new
    out.append(r)
    return out


def tailor(
    bank: Bank,
    contact: ResumeContact | None,
    job: Job,
    company: str,
    ask: Callable[[str, str], dict] | None,
) -> tuple[dict, Terms, list[Rewrite], list[str], bool]:
    """The tailored plan for a job: (plan, terms, what happened to each bullet, warnings,
    whether the AI rewrote it). ask is the AI model, None without one. When the AI fails the
    plan keeps the user's wording and a warning says why."""
    terms = job_terms(job, bank.skills)
    plan = make_plan(bank, contact, terms)
    warnings: list[str] = []
    rewrites: list[Rewrite] = []
    used_ai = False
    if ask is not None and (job.jd_text or "").strip():
        from app.llm import LLMError

        try:
            answer = ask(SYSTEM, ai_prompt(bank, contact, plan, job, company, terms))
            rewrites = apply_ai(bank, contact, plan, answer)
            used_ai = True
        except LLMError as exc:
            warnings.append(
                f"The AI model couldn't rewrite the bullets ({exc}) They keep your wording."
            )
    elif ask is None:
        warnings.append(
            "No AI model is set up, so the facts were picked and ordered for this job but keep "
            "your wording. Add a model on the Setup screen to have bullets rewritten."
        )
    if not (job.jd_text or "").strip() or job.partial:
        warnings.append(
            "Only a snippet of this job's description is known, so the tailoring is rough. Add "
            "the full description (Add a job, with the text pasted) for a better match."
        )
    if not rewrites:
        rewrites = [
            Rewrite(b["fact_id"], b["text"], b["text"]) for i in plan["items"] for b in i["bullets"]
        ] + [Rewrite(None, plan["summary"], plan["summary"])]
    return plan, terms, rewrites, warnings, used_ai


# --- checking a plan from the browser ---------------------------------------------------------


class PlanError(ValueError):
    """The plan can't be used. The message is shown to the user."""


def check_bullet(bank: Bank, parent_id: int, fact_id: int, text: str) -> str:
    """'' when the text is the fact's own wording or traces back to it; else why not."""
    fact = bank.by_id[fact_id]
    if text == (fact.text or fact.title):
        return ""
    if len(text) > MAX_BULLET_CHARS:
        return "Kept your wording: the rewrite was too long."
    problems = untraced(text, bank.sources_text([fact_id, parent_id]), bank.vocabulary)
    return describe(problems) if problems else ""


def check_summary(bank: Bank, contact: ResumeContact | None, ids: list[int], text: str) -> str:
    if text == ((contact.summary if contact else "") or ""):
        return ""
    if len(text) > 1200:
        return "Kept your summary: the rewrite was too long."
    if not ids:
        return "Kept your summary: the rewrite didn't say which facts it came from."
    source = [*ids]
    for i in ids:  # a role's bullets back up its summary line too
        source += [c.id for c in bank.children.get(i, [])]
    problems = untraced(text, bank.sources_text(source, contact), bank.vocabulary)
    if problems:
        shown = ", ".join(problems[:3])
        return f"Kept your summary: the rewrite added {shown}, which your fact bank doesn't say."
    return ""


def evidence(bank: Bank, c: str) -> list[int]:
    """Facts (in the resume or not) that show the user has skill c."""
    return [
        f.id for f in bank.facts if sk.in_text(c, _fact_text(f)) or sk.covers(c, user_skills([f]))
    ]


def validate(bank: Bank, contact: ResumeContact | None, raw: dict) -> dict:
    """Check a plan sent back by the browser and return a clean copy. Raises PlanError."""
    plan = {"v": VERSION, "items": [], "skills": [], "extra_skills": []}
    seen: set[int] = set()
    for item in raw.get("items") or []:
        f = bank.by_id.get(item.get("fact_id"))
        if f is None or f.parent_id is not None or f.kind == "skill" or f.id in seen:
            raise PlanError("The resume names a fact that isn't in your fact bank.")
        seen.add(f.id)
        bullets = []
        for b in item.get("bullets") or []:
            child = bank.by_id.get(b.get("fact_id"))
            text = re.sub(r"\s+", " ", str(b.get("text") or "")).strip()
            if child is None or child.parent_id != f.id or not text:
                raise PlanError("A bullet doesn't belong to its role or project.")
            if problem := check_bullet(bank, f.id, child.id, text):
                raise PlanError(f"“{clip(text, 80)}”: {problem}")
            bullets.append({"fact_id": child.id, "text": text})
        plan["items"].append({"fact_id": f.id, "bullets": bullets})
    for g in raw.get("skills") or []:
        f = bank.by_id.get(g.get("fact_id"))
        if f is None or f.kind != "skill":
            raise PlanError("A skills line isn't in your fact bank.")
        own = {t.lower(): t for t in f.tags or []}
        tags = [
            own[t.lower()] for t in g.get("tags") or [] if isinstance(t, str) and t.lower() in own
        ]
        if tags:
            plan["skills"].append({"fact_id": f.id, "tags": list(dict.fromkeys(tags))})
    for s in raw.get("extra_skills") or []:
        if not isinstance(s, str) or not s.strip():
            continue
        if not evidence(bank, sk.canon(s)):
            raise PlanError(f"{s} isn't in your fact bank, so it can't go on the resume.")
        plan["extra_skills"].append(s.strip())
    summary = re.sub(r"\s+", " ", str(raw.get("summary") or "")).strip()
    ids = [i for i in raw.get("summary_fact_ids") or [] if isinstance(i, int) and i in bank.by_id]
    if summary and (problem := check_summary(bank, contact, ids, summary)):
        raise PlanError(problem)
    plan["summary"], plan["summary_fact_ids"] = summary, ids
    if not plan["items"] and not plan["skills"]:
        raise PlanError("The resume is empty.")
    return plan


# --- rendering and the gap report ---------------------------------------------------------------


def render(bank: Bank, contact: ResumeContact | None, plan: dict, fallback_name: str) -> dict:
    """The plan as the resume template's data (same shape as the master resume's)."""
    sections = []
    for kind, title in SECTION_ORDER:
        if kind == "skill":
            groups = [
                {"title": bank.by_id[g["fact_id"]].title or "Skills", "tags": list(g["tags"])}
                for g in plan["skills"]
            ]
            extra = [s for s in plan.get("extra_skills") or [] if s]
            if extra:
                if groups:
                    have = {t.lower() for t in groups[0]["tags"]}
                    groups[0]["tags"] = [s for s in extra if s.lower() not in have] + groups[0][
                        "tags"
                    ]
                else:
                    groups = [{"title": "Skills", "tags": extra}]
            if groups:
                sections.append({"kind": kind, "title": title, "items": groups})
            continue
        items = [i for i in plan["items"] if bank.by_id[i["fact_id"]].kind == kind]
        if not items:
            continue
        if kind == "achievement":
            data = [bank.by_id[i["fact_id"]].text or bank.by_id[i["fact_id"]].title for i in items]
        else:
            data = [
                entry_data(bank.by_id[i["fact_id"]], [b["text"] for b in i["bullets"]])
                for i in items
            ]
        sections.append({"kind": kind, "title": title, "items": data})
    head = header_data(contact, bank.top(), fallback_name)
    head["summary"] = plan.get("summary", "")
    return {**head, "sections": sections}


def used_fact_ids(plan: dict) -> list[int]:
    ids = list(plan.get("summary_fact_ids") or [])
    for item in plan["items"]:
        ids.append(item["fact_id"])
        ids += [b["fact_id"] for b in item["bullets"]]
    ids += [g["fact_id"] for g in plan["skills"]]
    return list(dict.fromkeys(ids))


def data_text(data: dict) -> str:
    parts = [data.get("headline", ""), data.get("summary", "")]
    for s in data["sections"]:
        for it in s["items"]:
            if isinstance(it, str):
                parts.append(it)
            elif s["kind"] == "skill":
                parts.append(", ".join(it["tags"]))
            else:
                parts += [it["title"], it["text"], *it["bullets"], ", ".join(it["tags"])]
    return "\n".join(parts)


def gap_report(bank: Bank, terms: Terms, data: dict) -> dict:
    """The job's terms: on the resume, missing but true (TAIL-4: add them), missing and not in
    the fact bank (a skill gap)."""
    text = data_text(data)
    on_resume = {
        sk.canon(t): t
        for s in data["sections"]
        if s["kind"] == "skill"
        for g in s["items"]
        for t in g["tags"]
    }
    out: dict[str, list] = {"present": [], "missing_true": [], "missing_untrue": []}
    for c in sorted(terms.weights, key=lambda c: (-terms.weights[c], c)):
        entry = {"term": terms.shown[c], "required": terms.weights[c] >= 1.5}
        if sk.in_text(c, text) or sk.covers(c, on_resume):
            out["present"].append(entry)
        elif ids := evidence(bank, c):
            out["missing_true"].append({**entry, "fact_ids": ids[:5]})
        else:
            out["missing_untrue"].append(entry)
    return out
