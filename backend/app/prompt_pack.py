"""Claude prompt pack (FB-4): the fact bank, target JDs and instructions as one text to paste
into Claude by hand, and the reader for Claude's reply, which becomes proposed edits."""

import json

from pydantic import ValidationError

from app.llm import parse_json_reply
from app.models import Fact, ResumeContact
from app.resume_parse import NUMBER
from app.schemas import FactDraft, FactOut, ProposedChange

EDITABLE = list(FactDraft.model_fields)


def fact_json(f: Fact) -> dict:
    out = {"id": f.id, "kind": f.kind}
    for key in ("title", "org", "location", "start", "end", "text", "url"):
        if value := getattr(f, key):
            out[key] = value
    if f.current:
        out["current"] = True
    for key in ("metrics", "tags"):
        if value := getattr(f, key):
            out[key] = value
    return out


def bank_json(contact: ResumeContact | None, facts: list[Fact]) -> dict:
    facts = sorted(facts, key=lambda f: (f.sort_order, f.id))
    children: dict[int, list[dict]] = {}
    for f in facts:
        if f.parent_id is not None:
            children.setdefault(f.parent_id, []).append(fact_json(f))
    top = []
    for f in facts:
        if f.parent_id is None:
            item = fact_json(f)
            if f.id in children:
                item["children"] = children[f.id]
            top.append(item)
    c = contact or ResumeContact()
    return {
        "contact": {"headline": c.headline or "", "summary": c.summary or ""},
        "facts": top,
    }


INSTRUCTIONS = """You are helping me strengthen my resume. Below is my fact bank: every true \
thing about my career, as JSON. My job search app builds every resume from it, so it must \
stay true.

How to help:
1. Read the target job descriptions (if any) and my goal.
2. Ask me questions first if a fact is vague, for example to learn the impact, scale or \
numbers behind a bullet, or skills I used but didn't list. Only use what I confirm.
3. Then propose edits: clearer, stronger wording, metrics I gave you, missing skills I \
confirmed, and bullets that are weak or duplicated to delete.

Rules:
- Truth only. Never invent employers, titles, dates, numbers, skills or results. Anything \
new must come from my own answers in this chat.
- Keep each bullet to one line or two, starting with a strong verb.
- Use the terms from the job descriptions only where they truly describe my work.
- Don't change contact details; only facts.

When we're done, reply with ONE JSON code block in exactly this shape, and nothing else \
after it. I will paste it back into my app, which shows me each change to approve:

```json
{"changes": [
  {"op": "update", "fact_id": 12, "fact": {"text": "new wording"}, "reason": "why"},
  {"op": "add", "parent_id": 12, "fact": {"kind": "achievement", "text": "..."}, "reason": "why"},
  {"op": "add", "fact": {"kind": "skill", "title": "Cloud", "tags": ["AWS"]}, "reason": "why"},
  {"op": "delete", "fact_id": 34, "reason": "why"}
]}
```

In "update", include only the fields you change. Fact fields: kind (role, project, \
achievement, skill, education, link, certification), title, org, location, start and end \
("YYYY-MM"), current, text, metrics (list), url, tags (list). New bullets for a role or \
project are "achievement" facts with that fact's id as parent_id."""


def build_pack(contact: ResumeContact | None, facts: list[Fact], jds: list[str], goal: str) -> str:
    parts = ["# My resume fact bank\n", INSTRUCTIONS]
    if goal.strip():
        parts.append("## My goal\n\n" + goal.strip())
    jds = [j.strip() for j in jds if j.strip()]
    for i, jd in enumerate(jds, 1):
        parts.append(f"## Target job description {i}\n\n{jd[:12000]}")
    if not jds:
        parts.append("## Target job descriptions\n\nNone this time: improve the facts in general.")
    parts.append(
        "## My fact bank\n\n```json\n"
        + json.dumps(bank_json(contact, facts), indent=1, ensure_ascii=False)
        + "\n```"
    )
    return "\n\n".join(parts) + "\n"


def _known_numbers(contact: ResumeContact | None, facts: list[Fact]) -> set[str]:
    """Numbers already stated in the user's own words (not ids or dates)."""
    parts = [contact.summary or "", contact.headline or ""] if contact else []
    for f in facts:
        parts += [f.title, f.org, f.location, f.text, *f.metrics, *f.tags]
    return {n.replace(",", "") for n in NUMBER.findall(" ".join(parts))}


def _known_terms(facts: list[Fact]) -> str:
    return " ".join(" ".join([f.title, f.org, f.text, *f.tags, *f.metrics]) for f in facts).lower()


def _checks(draft: FactDraft, numbers: set[str], terms: str) -> list[str]:
    warnings = []
    text = " ".join([draft.title, draft.org, draft.text, *draft.metrics, *draft.tags])
    new_numbers = sorted({n.replace(",", "") for n in NUMBER.findall(text)} - numbers)
    if new_numbers:
        warnings.append(f"New numbers ({', '.join(new_numbers)}): approve only if they're true.")
    new_skills = [t for t in draft.tags if t.lower() not in terms]
    if new_skills:
        warnings.append(f"New skills ({', '.join(new_skills)}): approve only if you have them.")
    return warnings


def read_reply(
    reply: str, contact: ResumeContact | None, facts: list[Fact]
) -> tuple[list[ProposedChange], list[str]]:
    """Turn Claude's reply into proposed changes against the user's own facts."""
    try:
        data = parse_json_reply(reply)
    except ValueError:
        return [], ["Couldn't find the JSON block in that reply. Paste Claude's whole answer."]
    raw = data.get("changes") if isinstance(data, dict) else data
    if not isinstance(raw, list):
        return [], ['The reply has no "changes" list.']

    by_id = {f.id: f for f in facts}
    numbers, terms = _known_numbers(contact, facts), _known_terms(facts)
    changes: list[ProposedChange] = []
    errors: list[str] = []
    for n, item in enumerate(raw, 1):
        if not isinstance(item, dict) or item.get("op") not in ("add", "update", "delete"):
            errors.append(f"Change {n}: unknown operation, skipped.")
            continue
        op, reason = item["op"], str(item.get("reason") or "")[:500]
        fact_id = item.get("fact_id")
        fields = item.get("fact") if isinstance(item.get("fact"), dict) else {}
        fields = {k: v for k, v in fields.items() if k in EDITABLE and v is not None}
        if op in ("update", "delete"):
            existing = by_id.get(fact_id) if isinstance(fact_id, int) else None
            if existing is None:
                errors.append(f"Change {n}: fact {fact_id} isn't in your fact bank, skipped.")
                continue
            before = FactOut.model_validate(existing)
            if op == "delete":
                changes.append(ProposedChange(op=op, fact_id=fact_id, before=before, reason=reason))
                continue
            fields = {**before.model_dump(include=set(EDITABLE)), **fields, "kind": existing.kind}
        parent_id = item.get("parent_id") if op == "add" else None
        if parent_id is not None:
            parent = by_id.get(parent_id) if isinstance(parent_id, int) else None
            if parent is None or parent.kind not in ("role", "project"):
                errors.append(f"Change {n}: parent {parent_id} isn't a role or project, skipped.")
                continue
            fields["kind"] = "achievement"
        try:
            after = FactDraft(**{**fields, "children": []})
        except ValidationError as exc:
            msg = exc.errors()[0].get("msg", "invalid").removeprefix("Value error, ")
            errors.append(f"Change {n}: {msg}, skipped.")
            continue
        changes.append(
            ProposedChange(
                op=op,
                fact_id=fact_id if op == "update" else None,
                before=FactOut.model_validate(by_id[fact_id]) if op == "update" else None,
                after=after,
                parent_id=parent_id,
                reason=reason,
                warnings=_checks(after, numbers, terms),
            )
        )
    if not changes and not errors:
        errors.append("The reply has no changes.")
    return changes, errors
