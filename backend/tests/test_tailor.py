"""Milestone 5: tailored resumes (TAIL-1 to TAIL-5), with golden tests for the guardrail."""

import pytest
from sqlalchemy import select

from app import llm, tailor
from app.models import Company, Fact, Job, Match, ResumeContact, User

JD = """Backend Engineer at Acme Labs
We need someone to build REST APIs in Python and FastAPI on PostgreSQL, deployed with Docker.
Kubernetes is a plus. 0-2 years of experience.
""" + ("More about our product and team. " * 10)

PARSED = {
    "v": 1,
    "hash": "x",
    "required_skills": ["Python", "FastAPI", "PostgreSQL", "REST APIs", "Docker"],
    "nice_to_have_skills": ["Kubernetes", "Go"],
    "years_min": 0,
    "years_max": 2,
    "location": "Bengaluru",
    "work_mode": "hybrid",
    "salary": None,
    "seniority": "entry",
}


# --- the guardrail (TAIL-2), golden cases ---------------------------------------------------

SOURCE = (
    "Built a FastAPI service that cut report time by 40% | Python, FastAPI, PostgreSQL\n"
    "Associate Software Engineer Acme Corp"
)
VOCAB = set(tailor.sk.VOCABULARY)


@pytest.mark.parametrize(
    "rewrite",
    [
        "Built a Python FastAPI service on PostgreSQL that cut report time by 40%",
        "Cut report time 40% by building a FastAPI service backed by Postgres",
        "Designed and built a FastAPI service in Python, reducing report time by 40%",
    ],
)
def test_guardrail_accepts_rewording_of_the_same_facts(rewrite):
    assert tailor.untraced(rewrite, SOURCE, VOCAB) == []


@pytest.mark.parametrize(
    ("rewrite", "flag"),
    [
        ("Built a FastAPI service that cut report time by 60%", "60"),
        ("Built a FastAPI service for 2 million users", "2"),
        ("Built a FastAPI service on Kubernetes, cutting report time by 40%", "kubernetes"),
        ("Built a FastAPI service and Docker images, cutting report time by 40%", "docker"),
        ("Built a GraphQL and FastAPI service that cut report time by 40%", "graphql"),
        ("Built a FastAPI service on AWS Lambda that cut report time by 40%", "aws"),
        ("Built a FastAPI service with SQLAlchemy that cut report time by 40%", "SQLAlchemy"),
    ],
)
def test_guardrail_rejects_claims_not_in_the_facts(rewrite, flag):
    problems = tailor.untraced(rewrite, SOURCE, VOCAB)
    assert problems and any(flag.lower() in p.lower() for p in problems), problems


# --- fixtures -------------------------------------------------------------------------------


@pytest.fixture
def db(db_session_factory):
    with db_session_factory() as session:
        yield session


def add_facts(db, user_id: int) -> dict[str, Fact]:
    f: dict[str, Fact] = {}

    def add(key, **kw):
        fact = Fact(user_id=user_id, sort_order=len(f), **kw)
        db.add(fact)
        db.flush()
        f[key] = fact
        return fact

    add("role", kind="role", title="Associate Software Engineer", org="Acme Corp",
        start="2026-06", current=True, tags=["Python", "FastAPI", "PostgreSQL"])  # fmt: skip
    add("b_report", kind="achievement", parent_id=f["role"].id,
        text="Built a FastAPI service that cut report time by 40%", metrics=["40%"])  # fmt: skip
    add("b_docs", kind="achievement", parent_id=f["role"].id, text="Wrote onboarding docs")
    add("b_tests", kind="achievement", parent_id=f["role"].id,
        text="Wrote integration tests for 12 REST API endpoints", tags=["pytest"])  # fmt: skip
    add("intern", kind="role", title="Intern", org="Beta Labs", start="2025-01", end="2025-05")
    add("b_cron", kind="achievement", parent_id=f["intern"].id, text="Migrated cron jobs to Celery",
        tags=["Celery"])  # fmt: skip
    for i, (title, tags) in enumerate(
        [("Chat app", ["React"]), ("Blog", ["Hugo"]), ("CLI tool", ["Go"]),
         ("Job copilot", ["Python", "FastAPI"])]
    ):  # fmt: skip
        add(f"p{i}", kind="project", title=title, start=f"202{i + 2}", tags=tags)
    add("skills", kind="skill", title="Languages", tags=["TypeScript", "SQL", "Python"])
    add("hidden", kind="project", title="Old infra project", in_resume=False, tags=["Docker"])
    add("edu", kind="education", title="B.Tech", org="XYZ University", start="2021", end="2025")
    db.add(ResumeContact(user_id=user_id, full_name="Deva K", summary="Backend engineer."))
    db.commit()
    return f


def make_job(db, user_id: int, parsed=True) -> Job:
    co = Company(name="Acme Labs", normalized_name="acme labs")
    db.add(co)
    db.flush()
    job = Job(company_id=co.id, title="Backend Engineer", location="Bengaluru", jd_text=JD,
              partial=False, dedupe_key="acme|be|blr", url="https://x/1",
              jd_parsed=PARSED if parsed else None)  # fmt: skip
    db.add(job)
    db.flush()
    db.add(Match(user_id=user_id, job_id=job.id, via="manual", status="saved"))
    db.commit()
    return job


# --- selection and ordering (TAIL-1) and the gap report (TAIL-4) -------------------------


def test_plan_orders_bullets_projects_and_skills_by_the_job(db):
    user = User(email="a@b.c", password_hash="x")
    db.add(user)
    db.flush()
    f = add_facts(db, user.id)
    job = make_job(db, user.id)
    bank = tailor.Bank(list(db.scalars(select(Fact))))
    plan, terms, changes, warnings, used_ai = tailor.tailor(bank, None, job, "Acme Labs", None)
    assert not used_ai and warnings  # no model: wording kept, and it says so
    role = next(i for i in plan["items"] if i["fact_id"] == f["role"].id)
    assert role["bullets"][0]["fact_id"] == f["b_report"].id  # FastAPI + metrics first
    assert role["bullets"][-1]["fact_id"] == f["b_docs"].id
    projects = [i["fact_id"] for i in plan["items"] if bank.by_id[i["fact_id"]].kind == "project"]
    assert len(projects) == tailor.MAX_PROJECTS
    assert projects[0] == f["p3"].id and f["hidden"].id not in projects
    assert plan["skills"][0]["tags"][0] == "Python"  # matched skills first, all kept
    assert sorted(plan["skills"][0]["tags"]) == ["Python", "SQL", "TypeScript"]

    data = tailor.render(bank, None, plan, "Deva")
    gap = tailor.gap_report(bank, terms, data)
    terms_in = lambda key: {t["term"] for t in gap[key]}  # noqa: E731
    assert {"Python", "FastAPI", "PostgreSQL"} <= terms_in("present")
    assert "Docker" in terms_in("missing_true")  # only in a project left out of the resume
    assert "Kubernetes" in terms_in("missing_untrue")
    docker = next(t for t in gap["missing_true"] if t["term"] == "Docker")
    assert docker["fact_ids"] == [f["hidden"].id]


def test_ai_rewrites_pass_the_check_or_keep_the_original(db):
    user = User(email="a@b.c", password_hash="x")
    db.add(user)
    db.flush()
    f = add_facts(db, user.id)
    job = make_job(db, user.id)
    bank = tailor.Bank(list(db.scalars(select(Fact))))
    contact = db.get(ResumeContact, user.id)
    prompts = []

    def ask(system, prompt):
        prompts.append(prompt)
        return {
            "summary": "Backend engineer building Python and FastAPI services at Acme Corp.",
            "summary_fact_ids": [f["role"].id],
            "bullets": [
                {
                    "id": f["b_report"].id,
                    "text": "Built a Python FastAPI service on PostgreSQL, "
                    "cutting report time by 40%",
                },  # fmt: skip
                {
                    "id": f["b_tests"].id,
                    "text": "Wrote integration tests for 50 REST API endpoints",
                },
                {"id": f["b_cron"].id, "text": "Migrated cron jobs to Celery on Kubernetes"},
                {"id": 99999, "text": "Led a team of 10"},
            ],
        }

    plan, _terms, changes, warnings, used_ai = tailor.tailor(bank, contact, job, "Acme Labs", ask)
    assert used_ai and not warnings
    assert f"[{f['b_report'].id}]" in prompts[0] and "Kubernetes" in prompts[0]
    by_id = {c.fact_id: c for c in changes}
    assert by_id[f["b_report"].id].text.startswith("Built a Python FastAPI service")
    assert by_id[f["b_tests"].id].text == "Wrote integration tests for 12 REST API endpoints"
    assert "50" in by_id[f["b_tests"].id].note
    assert "kubernetes" in by_id[f["b_cron"].id].note.lower()
    assert by_id[None].text.startswith("Backend engineer building")
    texts = [b["text"] for i in plan["items"] for b in i["bullets"]]
    assert "Led a team of 10" not in texts
    # The whole plan passes the server-side check.
    assert tailor.validate(bank, contact, plan)["summary"] == plan["summary"]


def test_ai_failure_keeps_the_users_wording(db):
    user = User(email="a@b.c", password_hash="x")
    db.add(user)
    db.flush()
    add_facts(db, user.id)
    job = make_job(db, user.id, parsed=False)
    bank = tailor.Bank(list(db.scalars(select(Fact))))

    def ask(system, prompt):
        raise llm.RateLimited("The AI provider's free limit is used up for now.")

    plan, terms, changes, warnings, used_ai = tailor.tailor(bank, None, job, "Acme", ask)
    assert not used_ai and "free limit" in warnings[0]
    assert all(c.text == c.original for c in changes)
    assert "python" in terms.weights  # found in the text without the AI's reading


# --- the API (TAIL-3, TAIL-5) -------------------------------------------------------------


def _setup(authed, db_session_factory, settings, monkeypatch, answer=None):
    settings.llm_api_key = "test-key"
    with db_session_factory() as db:
        user = db.scalar(select(User))
        f = add_facts(db, user.id)
        job = make_job(db, user.id)
        ids = {k: v.id for k, v in f.items()}
    calls = []

    def fake(conf, system, prompt, timeout=90.0, client=None):
        calls.append(prompt)
        return answer(ids) if answer else {"bullets": [], "summary": ""}

    monkeypatch.setattr(llm, "chat_json", fake)
    return job.id, ids, calls


REWRITE = "Built a Python FastAPI service, cutting report time by 40%"


def test_preview_save_and_versions(authed, db_session_factory, settings, monkeypatch):
    job_id, ids, calls = _setup(
        authed, db_session_factory, settings, monkeypatch,
        lambda ids: {"bullets": [{"id": ids["b_report"], "text": REWRITE}]},
    )  # fmt: skip
    r = authed.post(f"/api/tailor/jobs/{job_id}/preview")
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["used_ai"] and len(calls) == 1 and p["documents"] == []
    assert p["master"]["sections"] and p["tailored"]["sections"]
    changed = [c for c in p["changes"] if c["text"] != c["original"]]
    assert [c["fact_id"] for c in changed] == [ids["b_report"]]

    # The preview PDF and the edited-plan render, before saving
    pdf = authed.post(f"/api/tailor/jobs/{job_id}/resume.pdf", json=p["plan"])
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    plan = p["plan"]
    plan["extra_skills"] = ["Docker"]  # missing but true: from a fact left out
    r = authed.post(f"/api/tailor/jobs/{job_id}/render", json=plan)
    assert r.status_code == 200, r.text
    assert "Docker" in {t["term"] for t in r.json()["gap"]["present"]}

    # Saved only when approved; the same plan twice is one version
    doc = authed.post(f"/api/tailor/jobs/{job_id}/documents", json=plan).json()
    again = authed.post(f"/api/tailor/jobs/{job_id}/documents", json=plan).json()
    assert doc["id"] == again["id"] and doc["title"] == "Backend Engineer at Acme Labs"
    assert authed.get(f"/api/tailor/documents?job_id={job_id}").json()[0]["id"] == doc["id"]
    pdf = authed.get(f"/api/tailor/documents/{doc['id']}/resume.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert "Acme_Labs" in pdf.headers["content-disposition"]

    # Marked as sent: kept for good (TAIL-5)
    assert authed.post(f"/api/tailor/documents/{doc['id']}/sent", json={"sent": True}).json()[
        "sent_at"
    ]
    assert authed.delete(f"/api/tailor/documents/{doc['id']}").status_code == 422
    authed.post(f"/api/tailor/documents/{doc['id']}/sent", json={"sent": False})
    assert authed.delete(f"/api/tailor/documents/{doc['id']}").status_code == 204


def test_server_rejects_an_edited_plan_with_untraceable_text(
    authed, db_session_factory, settings, monkeypatch
):
    job_id, ids, _calls = _setup(authed, db_session_factory, settings, monkeypatch)
    plan = authed.post(f"/api/tailor/jobs/{job_id}/preview").json()["plan"]
    role = next(i for i in plan["items"] if i["fact_id"] == ids["role"])

    role["bullets"][0]["text"] = "Built a FastAPI service that cut report time by 90%"
    r = authed.post(f"/api/tailor/jobs/{job_id}/documents", json=plan)
    assert r.status_code == 422 and "90" in r.json()["detail"]

    role["bullets"][0] = {"fact_id": ids["b_cron"], "text": "Migrated cron jobs to Celery"}
    r = authed.post(f"/api/tailor/jobs/{job_id}/documents", json=plan)
    assert r.status_code == 422  # a bullet moved under another role

    plan = authed.post(f"/api/tailor/jobs/{job_id}/preview").json()["plan"]
    plan["extra_skills"] = ["Kubernetes"]
    r = authed.post(f"/api/tailor/jobs/{job_id}/render", json=plan)
    assert r.status_code == 422 and "Kubernetes" in r.json()["detail"]

    plan["extra_skills"] = []
    plan["skills"][0]["tags"].append("Rust")  # a skill not in that group is dropped
    saved = authed.post(f"/api/tailor/jobs/{job_id}/documents", json=plan).json()
    assert "Rust" not in saved["plan"]["skills"][0]["tags"]


def test_other_users_jobs_and_versions_are_hidden(
    authed, db_session_factory, settings, monkeypatch
):
    job_id, _ids, _calls = _setup(authed, db_session_factory, settings, monkeypatch)
    plan = authed.post(f"/api/tailor/jobs/{job_id}/preview").json()["plan"]
    doc = authed.post(f"/api/tailor/jobs/{job_id}/documents", json=plan).json()
    authed.post("/api/auth/logout")
    from tests.conftest import register

    register(authed, email="friend@example.com")
    assert authed.post(f"/api/tailor/jobs/{job_id}/preview").status_code == 404
    assert authed.get(f"/api/tailor/documents/{doc['id']}").status_code == 404
