"""Milestone 2: resume import, fact bank, master resume PDF and Claude prompt pack."""

import io
import json

import httpx
import pytest
from docx import Document
from pypdf import PdfReader

from app import resume_parse
from app.llm import LLMConfig, parse_json_reply
from app.resume_pdf import render_pdf
from app.resume_text import UnreadableFile, extract_text
from app.schemas import normalize_date
from tests.conftest import register

RESUME = """Deva Kumar
deva@example.com | +91 98765 43210 | linkedin.com/in/deva-k

Summary
Backend engineer who likes fast APIs.

Experience
Associate Software Engineer | Acme Corp | Bengaluru
Jun 2026 - Present
• Built a FastAPI service that cut report time by 40%
• Wrote integration tests for 12 endpoints
Intern | Beta Labs
Jan 2025 - May 2025
- Migrated cron jobs to Celery

Projects
EmployExpress | 2026
• Job search copilot in Python and React

Skills
Languages: Python, TypeScript, SQL
Tools: Docker, Git

Education
B.Tech Computer Science | XYZ University | 2021 - 2025
"""


def docx_bytes(text: str) -> bytes:
    doc = Document()
    for line in text.splitlines():
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def pdf_bytes(text: str) -> bytes:
    import typst

    src = '#set page(paper: "a4")\n#set text(font: "Libertinus Serif")\n'
    src += "#raw(sys.inputs.body)"  # keep line breaks and bullets as they are
    return typst.compile(src.encode(), sys_inputs={"body": text})


# --- helpers ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "out"),
    [
        ("2024-03", "2024-03"),
        ("03/2024", "2024-03"),
        ("Mar 2024", "2024-03"),
        ("September, 2023", "2023-09"),
        ("Jan '25", "2025-01"),
        ("2021", "2021"),
        ("Present", ""),
        ("sometime", ""),
        ("2024-13", ""),
    ],
)
def test_normalize_date(raw, out):
    assert normalize_date(raw) == out


def test_parse_json_reply_tolerates_fences_and_words():
    assert parse_json_reply('Here you go:\n```json\n{"a": 1}\n```\nThanks') == {"a": 1}
    assert parse_json_reply('Sure! {"a": [1, 2]} done') == {"a": [1, 2]}
    with pytest.raises(ValueError):
        parse_json_reply("no json here")


# --- reading files ----------------------------------------------------------------


def test_extract_text_from_docx_and_pdf():
    assert "Acme Corp" in extract_text("cv.docx", docx_bytes(RESUME))
    text = extract_text("cv.pdf", pdf_bytes(RESUME))
    assert "Acme Corp" in text and "FastAPI" in text


@pytest.mark.parametrize(
    ("name", "data", "message"),
    [
        ("cv.doc", b"\xd0\xcf\x11\xe0 old word", "Old .doc"),
        ("cv.png", b"\x89PNG", "PDF or Word"),
        ("cv.pdf", b"", "empty"),
        ("cv.pdf", b"%PDF-1.4 garbage", "couldn't be read"),
    ],
)
def test_extract_text_rejects_bad_files(name, data, message):
    with pytest.raises(UnreadableFile, match=message):
        extract_text(name, data)


def test_extract_text_rejects_scanned_pdf():
    import typst

    blank = typst.compile(b'#set page(paper: "a4")\n#rect(width: 2cm)')
    with pytest.raises(UnreadableFile, match="scanned"):
        extract_text("cv.pdf", blank)


# --- parsing ------------------------------------------------------------------------


def test_simple_parser_finds_sections():
    contact, facts, _ = resume_parse.parse_simple(RESUME)
    assert contact.full_name == "Deva Kumar"
    assert contact.email == "deva@example.com"
    assert "fast APIs" in contact.summary
    roles = [f for f in facts if f.kind == "role"]
    assert [r.org for r in roles] == ["Acme Corp", "Beta Labs"]
    assert roles[0].title == "Associate Software Engineer"
    assert roles[0].start == "2026-06" and roles[0].current
    assert roles[1].end == "2025-05"
    assert len(roles[0].children) == 2
    assert "40%" in roles[0].children[0].text
    skills = {f.title: f.tags for f in facts if f.kind == "skill"}
    assert skills["Languages"] == ["Python", "TypeScript", "SQL"]
    edu = next(f for f in facts if f.kind == "education")
    assert edu.org == "XYZ University" and edu.end == "2025"
    project = next(f for f in facts if f.kind == "project")
    assert project.title == "EmployExpress" and project.org == "" and project.start == "2026"
    link = next(f for f in facts if f.kind == "link")
    assert link.title == "LinkedIn" and link.url == "https://linkedin.com/in/deva-k"


CONF = LLMConfig(base_url="https://api.groq.com/openai/v1", model="m", api_key="k")


def ai_client(payload, status=200, seen=None):
    def handler(req):
        if seen is not None:
            seen.append(json.loads(req.content))
        content = json.dumps(payload) if isinstance(payload, dict) else payload
        return httpx.Response(status, json={"choices": [{"message": {"content": content}}]})

    return httpx.Client(transport=httpx.MockTransport(handler))


AI_ANSWER = {
    "contact": {"full_name": "Deva Kumar", "email": "deva@example.com"},
    "facts": [
        {
            "kind": "role",
            "title": "Associate Software Engineer",
            "org": "Acme Corp",
            "start": "Jun 2026",
            "end": "Present",
            "children": [
                {"text": "Built a FastAPI service that cut report time by 40%", "metrics": "40%"},
                {"text": "Served 5000 users"},  # not in the resume
            ],
        },
        {"kind": "skill", "title": "Languages", "tags": ["Python", "SQL"]},
        {"kind": "role"},  # empty: skipped with a warning
    ],
}


def test_ai_parser_validates_and_flags_untraced_numbers():
    seen: list = []
    contact, facts, warnings, used_ai = resume_parse.parse_resume(
        RESUME, CONF, client=ai_client(AI_ANSWER, seen=seen)
    )
    assert used_ai
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert "Acme Corp" in seen[0]["messages"][1]["content"]
    assert contact.full_name == "Deva Kumar"
    role = facts[0]
    assert role.current and role.start == "2026-06" and role.end == ""
    assert role.children[0].kind == "achievement"
    assert role.children[0].metrics == ["40%"]
    assert any("5000" in w for w in warnings)
    assert any("Skipped" in w for w in warnings)
    assert len(facts) == 2


def test_ai_failure_falls_back_to_simple_parser():
    _, facts, warnings, used_ai = resume_parse.parse_resume(
        RESUME, CONF, client=ai_client({}, status=429)
    )
    assert not used_ai
    assert "free limit" in warnings[0]
    assert any(f.kind == "role" for f in facts)


# --- API: import ---------------------------------------------------------------------


def upload(client, data: bytes, name="cv.docx", source="resume"):
    return client.post("/api/profile/import", files={"file": (name, data)}, data={"source": source})


def test_import_preview_saves_nothing_then_apply(authed):
    r = upload(authed, docx_bytes(RESUME))
    assert r.status_code == 200, r.text
    preview = r.json()
    assert not preview["used_ai"]  # no key configured in tests
    assert "No AI model" in preview["warnings"][0]
    assert authed.get("/api/profile").json()["facts"] == []

    keep = [f for f in preview["facts"] if f["kind"] != "project"]
    r = authed.post(
        "/api/profile/import/apply",
        json={"source": "resume", "contact": preview["contact"], "facts": keep},
    )
    assert r.status_code == 200, r.text
    profile = authed.get("/api/profile").json()
    assert profile["contact"]["full_name"] == "Deva Kumar"
    facts = profile["facts"]
    assert all(f["source"] == "resume" and f["verified_at"] for f in facts)
    role = next(f for f in facts if f["org"] == "Acme Corp")
    bullets = [f for f in facts if f["parent_id"] == role["id"]]
    assert len(bullets) == 2 and all(b["kind"] == "achievement" for b in bullets)
    assert not any(f["kind"] == "project" for f in facts)
    assert r.json()["added"] == len(facts)

    # Re-importing with replace swaps the imported facts but keeps hand-made ones.
    authed.post("/api/profile/facts", json={"kind": "skill", "title": "Cloud", "tags": ["AWS"]})
    r = authed.post(
        "/api/profile/import/apply",
        json={"source": "resume", "facts": keep[:1], "replace_imported": True},
    )
    assert r.json()["deleted"] == len(facts)
    titles = {f["title"] for f in authed.get("/api/profile").json()["facts"]}
    assert "Cloud" in titles and "Intern" not in titles


def test_import_uses_ai_when_configured(authed, settings, monkeypatch):
    settings.llm_api_key = "shared-key"
    monkeypatch.setattr(
        resume_parse, "chat_json", lambda conf, *a, **k: AI_ANSWER if conf.api_key else None
    )
    r = upload(authed, pdf_bytes(RESUME), name="cv.pdf", source="linkedin")
    assert r.status_code == 200, r.text
    assert r.json()["used_ai"] and r.json()["source"] == "linkedin"


def test_import_rejects_unreadable_file(authed):
    r = upload(authed, b"hello", name="cv.png")
    assert r.status_code == 422
    assert "PDF or Word" in r.json()["detail"]


# --- API: fact bank -------------------------------------------------------------------


def test_fact_crud_and_isolation(authed, client):
    role = authed.post(
        "/api/profile/facts",
        json={"kind": "role", "title": "SDE", "org": "Acme", "start": "Jun 2026", "end": "now"},
    ).json()
    assert role["source"] == "user" and role["current"] and role["start"] == "2026-06"
    bullet = authed.post(
        "/api/profile/facts",
        json={"kind": "achievement", "text": "Shipped search", "parent_id": role["id"]},
    )
    assert bullet.status_code == 201
    bad = authed.post(
        "/api/profile/facts",
        json={"kind": "skill", "title": "X", "tags": ["Y"], "parent_id": role["id"]},
    )
    assert bad.status_code == 422
    assert authed.post("/api/profile/facts", json={"kind": "skill"}).status_code == 422

    r = authed.patch(
        f"/api/profile/facts/{role['id']}", json={"title": "Associate SDE", "end": "2026-11"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Associate SDE" and r.json()["org"] == "Acme"
    r = authed.patch(f"/api/profile/facts/{role['id']}", json={"current": True})
    assert r.json()["current"] and r.json()["end"] == ""
    assert authed.post(f"/api/profile/facts/{role['id']}/verify").status_code == 200

    # Another user sees none of it and can't touch it.
    authed.post("/api/auth/logout")
    register(client, email="friend@example.com")
    assert client.get("/api/profile").json()["facts"] == []
    assert client.delete(f"/api/profile/facts/{role['id']}").status_code == 404
    assert client.patch(f"/api/profile/facts/{role['id']}", json={"title": "x"}).status_code == 404
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": "deva@example.com", "password": "correct-horse"})

    # Deleting a role takes its achievements with it.
    assert client.delete(f"/api/profile/facts/{role['id']}").status_code == 204
    assert client.get("/api/profile").json()["facts"] == []


def test_contact_defaults_and_update(authed):
    contact = authed.get("/api/profile").json()["contact"]
    assert contact["email"] == "deva@example.com"
    r = authed.put("/api/profile/contact", json={"full_name": " Deva K ", "headline": "SDE"})
    assert r.json()["full_name"] == "Deva K"


# --- API: master resume -----------------------------------------------------------------


def seed(client):
    role = client.post(
        "/api/profile/facts",
        json={
            "kind": "role",
            "title": "Associate SDE",
            "org": "Acme",
            "start": "2026-06",
            "current": True,
            "tags": ["Python"],
        },
    ).json()
    client.post(
        "/api/profile/facts",
        json={
            "kind": "achievement",
            "parent_id": role["id"],
            "text": "Cut report time by 40% with a FastAPI service",
        },
    )
    client.post(
        "/api/profile/facts",
        json={"kind": "skill", "title": "Languages", "tags": ["Python", "SQL"]},
    )
    client.post(
        "/api/profile/facts",
        json={"kind": "link", "title": "GitHub", "url": "https://github.com/deva"},
    )
    client.post(
        "/api/profile/facts",
        json={"kind": "project", "title": "Hidden", "in_resume": False},
    )
    client.put("/api/profile/contact", json={"full_name": "Deva #Kumar *", "email": "d@x.io"})
    return role


def test_master_resume_pdf(authed):
    assert authed.get("/api/profile/resume.pdf").status_code == 422
    seed(authed)
    r = authed.get("/api/profile/resume.pdf")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert "Deva_Kumar_Resume.pdf" in r.headers["content-disposition"]
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
    for expected in (
        "Deva #Kumar *",
        "EXPERIENCE",
        "Associate SDE",
        "Jun 2026 – Present",
        "Cut report time by 40%",
        "Python, SQL",
        "github.com/deva",
    ):
        assert expected in text, expected
    assert "Hidden" not in text


def test_render_pdf_survives_markup_in_text():
    data = {
        "name": "A ] #b $c",
        "headline": "",
        "contact": [],
        "summary": "*x* _y_ @z",
        "sections": [],
    }
    assert render_pdf(data).startswith(b"%PDF")


# --- API: Claude prompt pack ------------------------------------------------------------


def test_prompt_pack_round_trip(authed):
    assert authed.post("/api/profile/prompt-pack", json={}).status_code == 422
    role = seed(authed)
    facts = authed.get("/api/profile").json()["facts"]
    bullet = next(f for f in facts if f["parent_id"] == role["id"])
    skill = next(f for f in facts if f["kind"] == "skill")

    pack = authed.post(
        "/api/profile/prompt-pack", json={"jds": ["Backend role, FastAPI, AWS"], "goal": "SDE 2"}
    ).json()
    assert pack["fact_count"] == len(facts)
    assert "Backend role, FastAPI, AWS" in pack["text"] and "SDE 2" in pack["text"]
    assert f'"id": {bullet["id"]}' in pack["text"]
    assert "Truth only" in pack["text"]

    reply = (
        "Here are the edits:\n```json\n"
        + json.dumps(
            {
                "changes": [
                    {
                        "op": "update",
                        "fact_id": bullet["id"],
                        "fact": {"text": "Cut report time 40% by building a FastAPI service"},
                        "reason": "verb first",
                    },
                    {
                        "op": "add",
                        "parent_id": role["id"],
                        "fact": {"text": "Served 3000 daily users", "tags": ["AWS"]},
                    },
                    {
                        "op": "add",
                        "parent_id": role["id"],
                        "fact": {"text": f"Mentored {role['id']} interns"},
                    },
                    {"op": "delete", "fact_id": skill["id"], "reason": "dupe"},
                    {"op": "delete", "fact_id": 99999},
                    {"op": "rename"},
                ]
            }
        )
        + "\n```"
    )
    preview = authed.post("/api/profile/prompt-pack/preview", json={"reply": reply}).json()
    assert len(preview["changes"]) == 4
    assert len(preview["errors"]) == 2
    update, add, mentor, remove = preview["changes"]
    assert mentor["warnings"], "fact ids must not count as numbers the user stated"
    assert update["before"]["text"].startswith("Cut report time by")
    assert update["after"]["kind"] == "achievement" and update["warnings"] == []
    assert add["after"]["kind"] == "achievement"
    assert any("3000" in w for w in add["warnings"])
    assert any("AWS" in w for w in add["warnings"])
    assert remove["before"]["id"] == skill["id"]
    # Nothing saved yet.
    assert len(authed.get("/api/profile").json()["facts"]) == len(facts)

    r = authed.post("/api/profile/prompt-pack/apply", json={"changes": [update, add, remove]})
    assert r.json() == {"added": 1, "updated": 1, "deleted": 1}
    after = authed.get("/api/profile").json()["facts"]
    assert next(f for f in after if f["id"] == bullet["id"])["text"].startswith(
        "Cut report time 40%"
    )
    new = next(f for f in after if f["text"] == "Served 3000 daily users")
    assert new["source"] == "claude" and new["parent_id"] == role["id"]
    assert not any(f["id"] == skill["id"] for f in after)


def test_prompt_reply_without_json(authed):
    seed(authed)
    r = authed.post("/api/profile/prompt-pack/preview", json={"reply": "Sounds good!"})
    assert r.json()["changes"] == [] and "JSON" in r.json()["errors"][0]


def test_json_mode_rejection_uses_failed_generation_or_retries():
    from app.llm import chat_json

    calls: list = []

    def rejecting(failed):
        def handler(req):
            body = json.loads(req.content)
            calls.append(body)
            if "response_format" in body:
                err = {"message": "Failed to validate JSON.", "code": "json_validate_failed"}
                if failed is not None:
                    err["failed_generation"] = failed
                return httpx.Response(400, json={"error": err})
            content = 'Here:\n```json\n{"facts": []}\n```'
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        return httpx.Client(transport=httpx.MockTransport(handler))

    gpt = LLMConfig(base_url="https://x/v1", model="openai/gpt-oss-20b", api_key="k")
    # Rejected output that still parses is used as is.
    assert chat_json(gpt, "s", "u", client=rejecting('{"ok": 1}')) == {"ok": 1}
    assert len(calls) == 1 and calls[0]["reasoning_effort"] == "low"
    # Otherwise one retry without JSON mode.
    calls.clear()
    assert chat_json(gpt, "s", "u", client=rejecting("")) == {"facts": []}
    assert len(calls) == 2 and "response_format" not in calls[1]


def test_llm_error_shows_provider_message():
    def handler(req):
        return httpx.Response(500, json={"error": {"message": "model overloaded"}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    _, _, warnings, used_ai = resume_parse.parse_resume(RESUME, CONF, client=client)
    assert not used_ai and "model overloaded" in warnings[0]
