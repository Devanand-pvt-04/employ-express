"""The Today page endpoint and database-side paging of the jobs list."""

from datetime import timedelta

from app import llm
from app.discovery.store import now_utc
from app.matching import parse

JD = "Backend engineer, 0-2 years. Python, FastAPI, PostgreSQL, Docker. Build payment APIs. "


def setup_prefs(client, **extra):
    p = client.get("/api/preferences").json()
    p.pop("updated_at", None)
    p.update(
        roles=[{"title": "Backend Engineer", "synonyms": ["SDE"]}],
        stacks=["Python", "FastAPI", "PostgreSQL"],
        locations=["Bengaluru"],
        score_threshold=40,
        **extra,
    )
    assert client.put("/api/preferences", json=p).status_code == 200


def add(client, title, company, jd=JD, status="new"):
    r = client.post(
        "/api/discovery/jobs",
        json={"url": "", "title": title, "company": company, "location": "Bengaluru",
              "jd_text": jd * 3},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    job = r.json()
    client.patch(f"/api/discovery/jobs/{job['id']}", json={"status": status})
    return job


def test_home_empty(authed):
    r = authed.get("/api/home")
    assert r.status_code == 200
    d = r.json()
    assert d["setup"]["done"] == 0
    assert d["setup"]["next_key"] == "job_gmail"
    assert d["setup"]["has_roles"] is False
    assert d["counts"]["good_matches"] == 0
    assert d["top_matches"] == []
    assert d["inbox"]["configured"] is False


def test_home_top_matches_and_tracking(authed, monkeypatch):
    def read(job, company, ask):
        skills = ["SQL", "Tableau"] if "SQL" in job.jd_text else ["Python", "FastAPI"]
        data = {"required_skills": skills, "core_skills": skills}
        job.jd_parsed = {"v": parse.VERSION, "hash": parse.text_hash(job), **parse.clean(data)}

    monkeypatch.setattr(llm, "config_for", lambda *a: llm.LLMConfig("https://x/v1", "m", "k"))
    monkeypatch.setattr(parse, "parse_job", read)
    setup_prefs(authed)
    a = add(authed, "Backend Engineer", "Acme")
    add(authed, "SDE 1", "Beta")
    add(authed, "Data Analyst", "Gamma", jd="SQL, Excel and Tableau dashboards. ")
    d = authed.get("/api/home").json()
    titles = [j["title"] for j in d["top_matches"]]
    assert "Backend Engineer" in titles and "Data Analyst" not in titles
    assert d["counts"]["good_matches"] == len(titles)
    assert d["setup"]["has_roles"] is True

    # A tracked job leaves the matches; an interview and a due follow-up show up.
    app = authed.post(
        "/api/tracker/applications", json={"job_id": a["id"], "state": "applied"}
    ).json()
    soon = (now_utc() + timedelta(days=2)).isoformat()
    past = (now_utc() - timedelta(days=1)).isoformat()
    r = authed.patch(
        f"/api/tracker/applications/{app['id']}",
        json={"interviews": [{"at": soon, "title": "Tech round", "note": ""}],
              "follow_up_at": past},
    )  # fmt: skip
    assert r.status_code == 200, r.text
    d = authed.get("/api/home").json()
    assert "Backend Engineer" not in [j["title"] for j in d["top_matches"]]
    assert d["counts"]["active_applications"] == 1
    assert [i["round"] for i in d["interviews"]] == ["Tech round"]
    assert d["counts"]["follow_ups_due"] == 1


def test_jobs_paging_in_database(authed):
    setup_prefs(authed)
    for i in range(7):
        add(authed, f"Backend Engineer {i}", f"Co{i}")
    add(authed, "Data Analyst", "Gamma", jd="SQL, Excel and Tableau dashboards. ")
    first = authed.get("/api/discovery/jobs?limit=3&sort=newest").json()
    rest = authed.get("/api/discovery/jobs?limit=10&offset=3&sort=newest").json()
    assert first["total"] == rest["total"] == 8
    ids = [j["id"] for j in first["items"] + rest["items"]]
    assert len(ids) == len(set(ids)) == 8

    roles = authed.get("/api/discovery/jobs?roles_only=true&limit=5&sort=newest").json()
    assert roles["total"] == 7
    assert len(roles["items"]) == 5
    assert all("Backend" in j["title"] for j in roles["items"])
    more = authed.get("/api/discovery/jobs?roles_only=true&limit=5&offset=5&sort=newest").json()
    assert len(more["items"]) == 2
