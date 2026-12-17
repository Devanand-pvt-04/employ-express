"""Milestone 5: the LinkedIn profile coach (COACH-1 to COACH-6)."""

import io
import zipfile
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import coach, linkedin, llm, tailor
from app.discovery.store import now_utc
from app.matching import digest
from app.models import (
    Company,
    Document,
    Fact,
    Job,
    Match,
    MatchState,
    Preference,
    ResumeContact,
    User,
)
from app.schemas import LinkedInPosition, LinkedInProfile

# Text as pypdf pulls it out of LinkedIn's "Save to PDF": the side column first.
PDF_TEXT = """Contact
deva@example.com
www.linkedin.com/in/deva-k (LinkedIn)
Top Skills
Java
HTML
Teamwork
Deva K
Student at XYZ University
Chennai, Tamil Nadu, India
Experience
Beta Labs
Intern
January 2025 - May 2025 (5 months)
Chennai, Tamil Nadu, India
Migrated cron jobs.
Education
XYZ University
Bachelor of Technology - BTech, Computer Science · (2021 - 2025)
Page 1 of 1
"""


def export_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "Profile.csv",
            "First Name,Last Name,Maiden Name,Address,Birth Date,Headline,Summary,Industry,"
            "Zip Code,Geo Location,Twitter Handles,Websites,Instant Messengers\n"
            'Deva,K,,,,"Backend Engineer | Python · FastAPI","I build APIs.",Software,,'
            '"Bengaluru, Karnataka, India",,,\n',
        )
        z.writestr(
            "Positions.csv",
            "Company Name,Title,Description,Location,Started On,Finished On\n"
            'Acme Corp,Software Engineer,,"Bengaluru",Jun 2026,\n'
            'Beta Labs,Intern,"Migrated cron jobs to Celery.",Chennai,Jan 2025,May 2025\n'
            "Gamma Inc,Freelancer,,,Jan 2024,Mar 2024\n",
        )
        z.writestr("Skills.csv", "Name\nPython\nFastAPI\nLeadership\n")
        z.writestr(
            "Education.csv",
            "School Name,Start Date,End Date,Notes,Degree Name,Activities\n"
            "XYZ University,2021,2025,,B.Tech,\n",
        )
    return buf.getvalue()


@pytest.fixture
def db(db_session_factory):
    with db_session_factory() as session:
        yield session


def seed(db, user_id: int) -> dict[str, int]:
    ids = {}

    def add(key, **kw):
        f = Fact(user_id=user_id, sort_order=len(ids), **kw)
        db.add(f)
        db.flush()
        ids[key] = f.id

    add("role", kind="role", title="Associate Software Engineer", org="Acme Corp",
        start="2026-06", current=True, tags=["Python", "FastAPI", "PostgreSQL"])  # fmt: skip
    add("b1", kind="achievement", parent_id=ids["role"],
        text="Built a FastAPI service that cut report time by 40%", metrics=["40%"])  # fmt: skip
    add("b2", kind="achievement", parent_id=ids["role"], text="Wrote tests for 12 endpoints")
    add("intern", kind="role", title="Intern", org="Beta Labs", start="2025-01", end="2025-04")
    add("skills", kind="skill", title="Tools", tags=["Docker", "Git"])
    add("edu", kind="education", title="B.Tech", org="XYZ University", start="2021", end="2025")
    db.add(ResumeContact(user_id=user_id, full_name="Deva K", location="Bengaluru"))
    pref = db.get(Preference, user_id)
    if pref is None:
        pref = Preference(user_id=user_id)
        db.add(pref)
    pref.roles = [{"title": "Backend Engineer", "synonyms": []}]
    pref.locations = ["Bengaluru", "Remote"]
    db.commit()
    return ids


def saved_jobs(db, user_id: int, n: int = 6, skills=("Python", "Docker", "Kubernetes")):
    co = Company(name="Acme Labs", normalized_name="acme labs")
    db.add(co)
    db.flush()
    for i in range(n):
        job = Job(company_id=co.id, title=f"Backend {i}", jd_text="x" * 300, partial=False,
                  dedupe_key=f"k{i}", jd_parsed={"v": 1, "hash": "h",
                                                 "required_skills": list(skills),
                                                 "nice_to_have_skills": []})  # fmt: skip
        db.add(job)
        db.flush()
        db.add(Match(user_id=user_id, job_id=job.id, via="watch", status="saved", score=70))
    db.commit()


# --- reading the upload (COACH-1) ----------------------------------------------------------


def test_reads_the_data_export():
    p = linkedin.read_export(export_zip())
    assert p.source == "export" and p.name == "Deva K"
    assert p.headline.startswith("Backend Engineer") and p.location.startswith("Bengaluru")
    acme = p.positions[0]
    assert (acme.company, acme.start, acme.current) == ("Acme Corp", "2026-06", True)
    assert (p.positions[1].end, p.positions[1].current) == ("2025-05", False)
    assert p.skills == ["Python", "FastAPI", "Leadership"]
    assert p.education == ["B.Tech · XYZ University"]


def test_reads_the_profile_pdf_layout_without_ai():
    p = linkedin.parse_pdf_text(PDF_TEXT)
    assert (p.name, p.headline) == ("Deva K", "Student at XYZ University")
    assert p.location == "Chennai, Tamil Nadu, India"
    assert p.top_skills == ["Java", "HTML", "Teamwork"]
    [intern] = p.positions
    assert (intern.company, intern.title, intern.start, intern.end) == (
        "Beta Labs", "Intern", "2025-01", "2025-05",
    )  # fmt: skip
    assert intern.description == "Migrated cron jobs."
    assert p.education[0].startswith("Bachelor of Technology")


def test_pdf_upload_uses_the_ai_when_there_is_one(monkeypatch):
    import typst

    src = '#set page(paper: "a4")\n#set text(font: "Libertinus Serif")\n#raw(sys.inputs.body)'
    pdf = typst.compile(src.encode(), sys_inputs={"body": PDF_TEXT})
    monkeypatch.setattr(
        linkedin,
        "chat_json",
        lambda *a, **k: {"name": "Deva K", "headline": "Student", "positions": [
            {"title": "Intern", "company": "Beta Labs", "start": "Jan 2025", "end": "Present"}],
            "top_skills": ["Java"]},
    )  # fmt: skip
    conf = llm.LLMConfig("https://x", "m", "k")
    p, notes = linkedin.read_upload("Profile.pdf", pdf, conf, 30)
    assert p.positions[0].current and p.positions[0].start == "2025-01" and not notes
    p, notes = linkedin.read_upload("Profile.pdf", pdf, None, 30)
    assert p.positions[0].company == "Beta Labs" and "without an AI model" in notes[0]


# --- the audit (COACH-2 to COACH-5) -------------------------------------------------------


def test_audit_finds_edits_and_inconsistencies(db):
    user = User(email="a@b.c", password_hash="x")
    db.add(user)
    db.flush()
    ids = seed(db, user.id)
    saved_jobs(db, user.id)
    profile = linkedin.parse_pdf_text(PDF_TEXT)
    bank = tailor.Bank(list(db.scalars(select(Fact))))
    pref = db.get(Preference, user.id)
    jd, basis, n = coach.jd_skills(db, user, pref)
    assert n == 6 and "6 jobs you saved" in basis
    assert [(s, c) for _c, s, c in jd] == [("Python", 6), ("Docker", 6), ("Kubernetes", 6)]

    edits, issues = coach.audit(profile, bank, db.get(ResumeContact, user.id), pref, jd)
    e = {x.id: x for x in edits}
    head = e["headline"].suggested
    assert head.startswith("Associate Software Engineer at Acme Corp | Python · Docker")
    assert head.endswith("Open to Backend Engineer roles") and len(head) <= 220
    assert ids["role"] in e["headline"].fact_ids
    about = e["about"].suggested
    assert "40%" in about and "Wrote tests for 12 endpoints" in about
    assert not tailor.untraced(about, bank.sources_text(e["about"].fact_ids), bank.vocabulary)
    assert f"role-{ids['role']}" in e  # missing on LinkedIn, with its bullets
    assert "• Built a FastAPI service" in e[f"role-{ids['role']}"].suggested
    assert e["location"].suggested == "Bengaluru"
    assert e["skills-add"].suggested.splitlines()[:2] == ["Python", "Docker"]
    assert "Kubernetes" not in e["skills-add"].suggested  # not in the fact bank
    assert e["skills-top"].suggested.splitlines() == ["Python", "Docker"]
    assert not any(x.startswith("edu-") for x in e)  # education is on LinkedIn

    i = {x.id: x for x in issues}
    dates = i[f"dates-{ids['intern']}"]
    assert dates.linkedin == "Jan 2025 – May 2025" and dates.fact_bank == "Jan 2025 – Apr 2025"
    assert i["li-skills"].add_skills == ["Java", "HTML", "Teamwork"]
    assert "no-current" in i
    table = coach.jd_table(jd, profile, bank)
    k8s = next(s for s in table if s.skill == "Kubernetes")
    assert not k8s.in_fact_bank and not k8s.on_linkedin


def test_a_good_profile_gets_few_edits(db):
    user = User(email="a@b.c", password_hash="x")
    db.add(user)
    db.flush()
    seed(db, user.id)
    profile = LinkedInProfile(
        source="export",
        headline="Associate Software Engineer at Acme Corp | Python · FastAPI | Backend Engineer",
        location="Bengaluru, Karnataka, India",
        about="I build backend services. " * 12 + "Cut report time by 40%.",
        skills=["Python", "FastAPI", "PostgreSQL", "Docker", "Git"],
        positions=[
            LinkedInPosition(
                title="Associate Software Engineer",
                company="Acme Corp",
                start="2026-06",
                current=True,
                description="Backend work. " * 10,
            ),
            LinkedInPosition(title="Intern", company="Beta Labs", start="2025-01", end="2025-04"),
        ],  # fmt: skip
        education=["B.Tech · XYZ University"],
    )
    bank = tailor.Bank(list(db.scalars(select(Fact))))
    pref = db.get(Preference, user.id)
    edits, issues = coach.audit(profile, bank, db.get(ResumeContact, user.id), pref, [])
    assert [e.id for e in edits] == ["skills-top"]
    assert issues == []


# --- the API and reminders (COACH-4, COACH-6) ------------------------------------------------


def _me(db):
    return db.scalar(select(User).where(User.email == "deva@example.com"))


def test_upload_mark_applied_and_refresh(authed, db_session_factory):
    files = {"file": ("export.zip", export_zip(), "application/zip")}
    r = authed.post("/api/coach/upload", files=files)
    assert r.status_code == 422 and "facts first" in r.json()["detail"]
    with db_session_factory() as db:
        seed(db, _me(db).id)
    r = authed.post("/api/coach/upload", files=files)
    assert r.status_code == 201, r.text
    audit = r.json()
    assert audit["profile"]["source"] == "export"
    assert "no saved jobs yet" in audit["jd_basis"]
    issue_ids = {i["id"] for i in audit["issues"]}
    assert {"li-role-0", "li-skills"} <= issue_ids  # Gamma Inc, Leadership
    gamma = next(i for i in audit["issues"] if i["id"] == "li-role-0")
    assert gamma["add_role"]["company"] == "Gamma Inc"
    edit = audit["edits"][0]["id"]

    r = authed.patch(f"/api/coach/audits/{audit['id']}/edits/{edit}", json={"applied": True})
    assert next(e for e in r.json()["edits"] if e["id"] == edit)["applied_at"]
    status = authed.get("/api/coach/status").json()
    assert status["applied"] == 1 and status["reminder"] == ""

    fresh = authed.post(f"/api/coach/audits/{audit['id']}/refresh").json()
    assert fresh["id"] != audit["id"]
    assert next(e for e in fresh["edits"] if e["id"] == edit)["applied_at"]  # carried over
    assert authed.get("/api/coach/audits/latest").json()["id"] == fresh["id"]
    assert len(authed.get("/api/coach/audits").json()) == 2

    bad = authed.post("/api/coach/upload", files={"file": ("x.txt", b"hello", "text/plain")})
    assert bad.status_code == 422


def test_reminders_monthly_and_for_new_skills(db, settings):
    user = User(email="a@b.c", password_hash="x", timezone="Asia/Kolkata")
    db.add(user)
    db.flush()
    seed(db, user.id)
    now = now_utc()
    assert "Upload your LinkedIn profile" in coach.reminder(db, user, None, now)
    assert coach.reminder(db, user, now - timedelta(days=3), now) == ""  # at most weekly

    doc = Document(user_id=user.id, kind=coach.KIND, created_at=now - timedelta(days=10),
                   content={"profile": {"skills": ["Python"]},
                            "jd_skills": [{"skill": "Python"}]})  # fmt: skip
    db.add(doc)
    db.commit()
    assert coach.reminder(db, user, None, now) == ""
    saved_jobs(db, user.id, skills=("Python", "Kubernetes", "Go"))
    note = coach.reminder(db, user, None, now)
    assert "Kubernetes" in note and "Go" in note and "Python" not in note

    doc.created_at = now - timedelta(days=31)
    db.commit()
    assert "31 days" in coach.reminder(db, user, None, now)

    # The digest carries it and records that it reminded
    pref = db.get(Preference, user.id)
    pref.notify_telegram = False
    db.commit()
    from app import notify

    sent = []
    orig = notify.send_email
    notify.send_email = lambda db_, uid, subject, text, html_, s: (
        sent.append(text) or notify.Sent("email", True, "Emailed")
    )
    try:
        digest.send_for(db, user, settings, "2026-12-17")
    finally:
        notify.send_email = orig
    assert "LinkedIn: It's been" in sent[0]
    assert db.get(MatchState, user.id).coach_reminded_at is not None
    assert digest.build(db, user, pref, settings).coach_note == ""
