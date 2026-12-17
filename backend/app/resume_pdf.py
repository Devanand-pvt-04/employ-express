"""Master resume PDF from the fact bank (FB-3).

An ATS-safe single-column layout: real text, standard section names, no tables, columns or
icons. Typst runs in-process from its Python wheel, so nothing touches the disk. The data is
passed as JSON, never pasted into the template, so no user text can break the markup.
"""

import json
import re

from app.models import Fact, ResumeContact

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()

TEMPLATE = r"""
#let d = json(bytes(sys.inputs.data))
#set document(title: d.name + " resume", author: d.name)
#set page(paper: "a4", margin: (x: 1.6cm, y: 1.4cm))
#set text(font: "Libertinus Serif", size: 10.5pt, lang: "en")
#set par(justify: false, leading: 0.55em)
#set list(indent: 0.4em, body-indent: 0.5em, spacing: 0.45em)

#let section(title) = {
  v(0.7em)
  text(size: 11.5pt, weight: "bold", upper(title))
  v(-0.6em)
  line(length: 100%, stroke: 0.5pt)
  v(-0.2em)
}
#let entry(e) = {
  block(breakable: false)[
    #grid(columns: (1fr, auto), gutter: 0.5em,
      [*#e.title*#if e.org != "" [, #e.org]#if e.location != "" [ · #e.location]],
      align(right, e.dates))
    #if e.url != "" [ #text(size: 9.5pt, e.url) \ ]
    #if e.text != "" [ #e.text ]
    #if e.bullets.len() > 0 { list(..e.bullets) }
    #if e.tags.len() > 0 [ #text(size: 9.5pt)[_Tech:_ #e.tags.join(", ")] ]
  ]
}

#align(center)[
  #text(size: 20pt, weight: "bold", d.name)
  #if d.headline != "" [ \ #text(size: 11pt, d.headline) ]
  #if d.contact.len() > 0 [ \ #text(size: 9.5pt, d.contact.join("  ·  ")) ]
]

#if d.summary != "" { section("Summary"); d.summary }
#for s in d.sections {
  section(s.title)
  if s.kind == "skill" {
    for g in s.items [ *#g.title:* #g.tags.join(", ") \ ]
  } else if s.kind == "achievement" {
    list(..s.items)
  } else {
    for (i, e) in s.items.enumerate() {
      if i > 0 { v(0.55em) }
      entry(e)
    }
  }
}
"""

SECTION_ORDER = [
    ("role", "Experience"),
    ("project", "Projects"),
    ("skill", "Skills"),
    ("education", "Education"),
    ("certification", "Certifications"),
    ("achievement", "Achievements"),
]


def _month(value: str) -> str:
    if len(value) == 7:
        return f"{MONTHS[int(value[5:]) - 1]} {value[:4]}"
    return value


def date_range(f: Fact) -> str:
    start, end = _month(f.start), "Present" if f.current else _month(f.end)
    if start and end and start != end:
        return f"{start} – {end}"
    return start or end


def resume_data(contact: ResumeContact | None, facts: list[Fact], fallback_name: str) -> dict:
    facts = sorted((f for f in facts if f.in_resume), key=lambda f: (f.sort_order, f.id))
    children: dict[int, list[Fact]] = {}
    for f in facts:
        if f.parent_id is not None:
            children.setdefault(f.parent_id, []).append(f)
    top = [f for f in facts if f.parent_id is None]

    sections = []
    for kind, title in SECTION_ORDER:
        items = [f for f in top if f.kind == kind]
        if not items:
            continue
        if kind == "skill":
            data = [{"title": f.title or "Skills", "tags": f.tags} for f in items if f.tags]
        elif kind == "achievement":
            data = [f.text or f.title for f in items]
        else:
            # Newest first: ongoing, then by end or start date.
            items.sort(key=lambda f: (f.current, f.end or f.start, f.start), reverse=True)
            data = [
                entry_data(f, [c.text or c.title for c in children.get(f.id, [])]) for f in items
            ]
        if data:
            sections.append({"kind": kind, "title": title, "items": data})

    return {**header_data(contact, top, fallback_name), "sections": sections}


def entry_data(f: Fact, bullets: list[str]) -> dict:
    """One role, project, degree or certification as the template shows it."""
    if f.kind == "achievement":
        title, text = f.text, ""
    else:
        title, text = f.title, f.text
    return {
        "title": title,
        "org": f.org,
        "location": f.location,
        "dates": date_range(f),
        "url": f.url if f.kind != "link" else "",
        "text": text,
        "bullets": bullets,
        "tags": f.tags if f.kind in ("role", "project") else [],
    }


def header_data(contact: ResumeContact | None, top: list[Fact], fallback_name: str) -> dict:
    """Name, headline, contact line (with profile links) and summary."""
    c = contact or ResumeContact()
    links = [re.sub(r"^https?://(www\.)?", "", f.url) for f in top if f.kind == "link" and f.url]
    return {
        "name": c.full_name or fallback_name,
        "headline": c.headline or "",
        "contact": [v for v in (c.email, c.phone, c.location) if v] + links,
        "summary": c.summary or "",
    }


def render_pdf(data: dict) -> bytes:
    import typst

    return typst.compile(TEMPLATE.encode(), sys_inputs={"data": json.dumps(data)})
