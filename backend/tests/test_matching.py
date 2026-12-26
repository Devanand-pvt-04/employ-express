"""Milestone 4: JD parsing, fit scores and hard filters, scoring runs, digests."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app import llm, notify
from app.discovery import alerts
from app.discovery.store import now_utc
from app.matching import digest, parse, places, titles
from app.matching import run as matching
from app.matching import skills as sk
from app.matching.score import load_profile, score_job, years_from_text
from app.models import Company, Credential, Fact, Job, Match, MatchState, Preference, User
from app.security import encrypt_secret

JD = """About the role
We're hiring a Backend Engineer to build APIs in Python and FastAPI on PostgreSQL.
You'll deploy with Docker on AWS. 0-2 years of experience. Kafka is a plus.
""" + ("More about the team and our product. " * 10)


@pytest.fixture
def db(db_session_factory):
    with db_session_factory() as session:
        yield session


def make_user(db, email="deva@example.com", **pref) -> User:
    user = User(email=email, password_hash="x", timezone="Asia/Kolkata")
    db.add(user)
    db.flush()
    defaults = dict(
        roles=[{"title": "Backend Engineer", "synonyms": ["SDE"]}],
        stacks=["Python", "FastAPI", "PostgreSQL"],
        exp_min=0,
        exp_max=2,
        locations=["Bangalore"],
        work_modes=["hybrid", "remote"],
        score_threshold=60,
        digest_size=10,
    )
    defaults.update(pref)
    db.add(Preference(user_id=user.id, **defaults))
    db.commit()
    return user


def make_job(db, user, title="Backend Engineer", company="Acme Labs", location="Bengaluru",
             jd=JD, partial=False, work_mode="hybrid", **kw) -> tuple[Job, Match]:  # fmt: skip
    co = db.scalar(select(Company).where(Company.name == company))
    if co is None:
        co = Company(name=company, normalized_name=company.lower())
        db.add(co)
        db.flush()
    job = Job(
        company_id=co.id, title=title, location=location, work_mode=work_mode, url="https://x/1",
        jd_text=jd, partial=partial, dedupe_key=f"{company}|{title}|{location}", **kw,
    )  # fmt: skip
    db.add(job)
    db.flush()
    match = Match(user_id=user.id, job_id=job.id, via="watch", status="new")
    db.add(match)
    db.commit()
    return job, match


PARSED = {
    "required_skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "AWS"],
    "core_skills": ["Python", "FastAPI"],
    "nice_to_have_skills": ["Kafka"],
    "students_only": False,
    "years_min": 0,
    "years_max": 2,
    "location": "Bengaluru",
    "work_mode": "hybrid",
    "salary": {"min": 1200000, "max": 1800000, "currency": "inr", "period": "year"},
    "seniority": "entry",
}
READ = {"v": parse.VERSION, "hash": "x", **PARSED}


# --- skills and text --------------------------------------------------------------------


def test_skill_aliases_and_text_search():
    assert sk.canon("Postgres") == sk.canon("PostgreSQL") == "postgresql"
    assert sk.canon("Amazon Web Services (AWS)") == "aws"
    text = "We use Go, Node.js and k8s. Go to market fast; the rest of the team. C# too."
    assert sk.in_text("Golang", text)
    assert sk.in_text("node", text) and sk.in_text("kubernetes", text)
    assert not sk.in_text("javascript", text)  # "js" inside Node.js isn't JavaScript
    assert not sk.in_text("go", "go to market") and not sk.in_text("rest api", "the rest")
    assert sk.in_text("c#", text) and not sk.in_text("c", "plan c")
    assert sk.covers("AWS Lambda", {"aws": "AWS"})
    assert not sk.covers("Java", {"javascript": "JavaScript"})


def test_years_from_text():
    assert years_from_text("Needs 3+ years of experience in Java") == (3, None)
    assert years_from_text("2-4 yrs experience") == (2, 4)
    assert years_from_text("We have 10 years in business") == (None, None)


# --- parsing (MATCH-1) --------------------------------------------------------------------


def test_parse_cleans_the_answer_and_is_cached(db):
    user = make_user(db)
    job, _ = make_job(db, user)
    calls = []

    def ask(system, prompt):
        calls.append(prompt)
        return {
            **PARSED,
            "years_min": "5",
            "years_max": 3,
            "work_mode": "On-site",
            "required_skills": ["Python", "python", "", "x" * 100],
            "core_skills": ["python"],
            "seniority": "guru",
        }

    assert parse.needs_parse(job)
    out = parse.parse_job(job, "Acme Labs", ask)
    assert out["required_skills"] == ["Python", "x" * 59 + "…"]
    assert (out["years_min"], out["years_max"]) == (3, 5)
    assert out["work_mode"] == "onsite" and out["seniority"] == ""
    assert out["salary"]["currency"] == "INR"
    assert "Acme Labs" in calls[0] and "Backend Engineer" in calls[0]
    assert not parse.needs_parse(job)
    job.jd_text = JD + " Now with Rust."
    assert parse.needs_parse(job)


def test_snippets_and_short_text_are_not_sent_to_the_ai(db):
    user = make_user(db)
    job, _ = make_job(db, user, partial=True)
    assert not parse.needs_parse(job)
    job2, _ = make_job(db, user, title="SDE", jd="short")
    assert not parse.needs_parse(job2)


# --- scoring and hard filters (MATCH-2, MATCH-3) -------------------------------------------


def _score(db, user, job):
    return score_job(load_profile(db, user.id), job, db.get(Company, job.company_id))


def test_good_match_scores_high_with_reasons(db):
    user = make_user(db)
    job, _ = make_job(db, user, jd_parsed=READ)
    r = _score(db, user, job)
    assert r.source == "ai" and not r.filtered
    texts = [x["text"] for x in r.reasons]
    assert any("Title matches Backend Engineer" in t for t in texts)
    assert any(t.startswith("Has 3 of 5 required skills") for t in texts)
    assert any("Missing required: Docker, AWS" in t for t in texts)
    assert any("within your band" in t for t in texts)
    assert 60 <= r.score <= 90


def test_fact_bank_skills_count(db):
    user = make_user(db)
    db.add(
        Fact(user_id=user.id, kind="skill", title="Cloud", tags=["Docker", "Amazon Web Services"])
    )
    db.commit()
    job, _ = make_job(db, user, jd_parsed=READ)
    r = _score(db, user, job)
    assert any(t["text"].startswith("Has 5 of 5 required") for t in r.reasons)


def test_keyword_score_without_ai(db):
    user = make_user(db)
    job, _ = make_job(db, user)
    r = _score(db, user, job)
    assert r.source == "keywords"
    assert any("Mentions your skills: Python, FastAPI, PostgreSQL" in x["text"] for x in r.reasons)
    other, _ = make_job(db, user, title="Sales Manager", jd="Sell things. " * 30)
    low = _score(db, user, other)
    assert low.score < r.score - 30
    assert any("doesn't match your target roles" in x["text"] for x in low.reasons)


@pytest.mark.parametrize(
    ("pref", "job_kw", "why"),
    [
        ({"excluded_companies": ["ACME LABS Pvt Ltd"]}, {}, "excluded companies"),
        ({"exclude_keywords": ["fastapi"]}, {}, "exclude list"),
        ({}, {"location": "Pune", "work_mode": "onsite"}, "you want hybrid, remote"),
        ({}, {"location": "Pune"}, "Location Pune isn't one of your locations"),
        ({"work_modes": ["hybrid"]}, {"location": "Remote", "work_mode": "remote"}, "remote"),
        ({}, {"jd": JD.replace("0-2 years", "5+ years")}, "Asks for 5+ years"),
    ],
)
def test_hard_filters(db, pref, job_kw, why):
    user = make_user(db, **pref)
    job, _ = make_job(db, user, **job_kw)
    r = _score(db, user, job)
    assert r.filtered
    assert why in r.reasons[0]["text"] and r.reasons[0]["filter"]


def test_country_location_accepts_its_cities(db):
    user = make_user(db, locations=["India"])
    job, _ = make_job(db, user, location="Hyderabad")
    assert not _score(db, user, job).filtered


def test_senior_title_is_marked_down_for_an_early_career_band(db):
    user = make_user(db)
    job, _ = make_job(db, user, title="Senior Backend Engineer", jd_parsed=READ)
    plain, _ = make_job(db, user, location="Bangalore", jd_parsed=READ)
    senior = _score(db, user, job)
    assert any("reads senior" in x["text"] for x in senior.reasons)
    assert senior.score < _score(db, user, plain).score


# --- scoring runs ------------------------------------------------------------------------


def test_score_user_scores_and_rescores_on_changes(db):
    user = make_user(db)
    job, match = make_job(db, user)
    assert matching.score_user(db, user.id) == 1
    assert match.score is not None and match.scored_at is not None
    assert matching.score_user(db, user.id) == 0  # nothing changed
    pref = db.get(Preference, user.id)
    pref.excluded_companies = ["Acme Labs"]
    db.commit()
    assert matching.score_user(db, user.id) == 1
    assert match.filtered
    job.jd_text = JD + " updated"
    db.commit()
    assert matching.score_user(db, user.id) == 1


class FakeAI:
    def __init__(self, fail=None):
        self.calls = 0
        self.fail = fail

    def __call__(self, conf, system, prompt, timeout=None, client=None):
        self.calls += 1
        if self.fail:
            raise self.fail
        return PARSED


def _with_key(db, user, settings):
    db.add(Credential(user_id=user.id, kind="llm", settings={},
                      secret_encrypted=encrypt_secret("gsk_test", settings)))  # fmt: skip
    db.commit()


def test_run_reads_promising_jobs_only_within_the_cap(db, settings, monkeypatch):
    user = make_user(db)
    _with_key(db, user, settings)
    ai = FakeAI()
    monkeypatch.setattr(llm, "chat_json", ai)
    good = [make_job(db, user, title="Backend Engineer", location=f"Bengaluru {i}")[0]
            for i in range(3)]  # fmt: skip
    bad, _ = make_job(db, user, title="Sales Manager", jd="Sell things. " * 30)
    filtered, _ = make_job(db, user, location="Pune", work_mode="onsite")
    out = matching.run(db, settings, 60, ai_per_key=2)
    assert ai.calls == 2 and out["ai_read"] == 2
    assert bad.jd_parsed is None and filtered.jd_parsed is None
    read = [j for j in good if j.jd_parsed]
    assert len(read) == 2
    m = db.scalar(select(Match).where(Match.job_id == read[0].id))
    assert m.score_source == "ai"


def test_run_stops_reading_when_rate_limited(db, settings, monkeypatch):
    user = make_user(db)
    _with_key(db, user, settings)
    ai = FakeAI(fail=llm.RateLimited("limit", retry_after=None))
    monkeypatch.setattr(llm, "chat_json", ai)
    for i in range(3):
        make_job(db, user, location=f"Bengaluru {i}")
    out = matching.run(db, settings, 60, ai_per_key=3)
    assert ai.calls == 1 and out["ai_read"] == 0 and out["errors"]
    assert out["scored"] == 3


# --- digest (NOT-1, NOT-2, NOT-4) --------------------------------------------------------


def test_digest_due_after_its_time_once_per_day(db, settings):
    user = make_user(db, digest_time="08:00")
    pref = db.get(Preference, user.id)
    ist = lambda h, m=0: datetime(2026, 12, 16, h, m, tzinfo=UTC) - timedelta(hours=5, minutes=30)  # noqa: E731
    assert digest.due(user, pref, None, settings, ist(7, 59)) == "2026-12-15"  # yesterday's
    state = MatchState(user_id=user.id, digest_date="2026-12-15")
    assert digest.due(user, pref, state, settings, ist(7, 59)) is None
    assert digest.due(user, pref, state, settings, ist(8, 5)) == "2026-12-16"
    state.digest_date = "2026-12-16"
    assert digest.due(user, pref, state, settings, ist(23, 5)) is None
    # A late digest time isn't skipped when the hourly run falls after midnight.
    pref.digest_time = "23:30"
    state.digest_date = "2026-12-15"
    assert digest.due(user, pref, state, settings, ist(23, 5)) is None
    assert digest.due(user, pref, state, settings, ist(23, 5) + timedelta(hours=1)) == "2026-12-16"
    pref.notify_email = pref.notify_telegram = False
    assert digest.due(user, pref, None, settings, ist(9)) is None


def test_digest_lists_top_matches_above_threshold(db, settings):
    settings.app_url = "https://ee.pages.dev/"
    user = make_user(db, digest_size=1)
    a, ma = make_job(db, user, jd_parsed=READ)
    b, mb = make_job(db, user, location="Bangalore", jd_parsed=READ)
    c, mc = make_job(db, user, title="Sales Manager", jd="Sell. " * 50)
    matching.score_user(db, user.id)
    assert ma.score >= 60 and mc.score < 60
    d = digest.build(db, user, db.get(Preference, user.id), settings)
    assert len(d.match_ids) == 1 and d.match_ids[0] in (ma.id, mb.id) and d.more == 1
    assert "1 new match scoring 60+" in d.text
    assert "https://ee.pages.dev/jobs" in d.text and "Sales Manager" not in d.text
    assert "<b>" in d.telegram and "<a href=" in d.html


def _channels(db, user, settings):
    db.add(Credential(user_id=user.id, kind="smtp",
                      settings={"host": "smtp.gmail.com", "port": 465, "username": "job@gmail.com"},
                      secret_encrypted=encrypt_secret("app pass", settings)))  # fmt: skip
    db.add(Credential(user_id=user.id, kind="telegram", settings={"chat_id": "42"},
                      secret_encrypted=encrypt_secret("123:abc", settings)))  # fmt: skip
    db.commit()


def test_run_all_sends_once_and_marks_jobs(db, settings, monkeypatch):
    user = make_user(db)
    _channels(db, user, settings)
    _, match = make_job(db, user, jd_parsed=READ)
    matching.score_user(db, user.id)
    sent = []

    def fake(channel, ok, message):
        return lambda *a, **k: sent.append(channel) or notify.Sent(channel, ok, message)

    monkeypatch.setattr(notify, "send_email", fake("email", True, "Emailed"))
    monkeypatch.setattr(notify, "send_telegram", fake("telegram", False, "Nope"))
    out = digest.run_all(db, settings)
    assert out[user.id]["ok"] and sent == ["email", "telegram"]
    assert match.digested_at is not None
    state = db.get(MatchState, user.id)
    assert state.digest_ok and "Emailed" in state.digest_message and "Nope" in state.digest_message
    assert digest.run_all(db, settings) == {}  # not again today
    # Tomorrow's digest won't repeat the job.
    state.digest_date = "2000-01-01"
    db.commit()
    d = digest.build(db, user, db.get(Preference, user.id), settings)
    assert d.match_ids == [] and "No new matches" in d.text


def test_telegram_message_is_sent_in_parts(db, settings):
    user = make_user(db)
    _channels(db, user, settings)
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        r = notify.send_telegram(db, user.id, ("x" * 3000 + "\n\n") * 3, settings, client=client)
    assert r.ok and len(seen) == 3
    assert b'"parse_mode":"HTML"' in seen[0].content.replace(b" ", b"")
    assert "/bot123:abc/sendMessage" in str(seen[0].url)


def test_email_goes_from_the_job_gmail_to_itself(db, settings, monkeypatch):
    user = make_user(db)
    _channels(db, user, settings)
    box = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            box["host"] = host

        def login(self, u, p):
            box["login"] = (u, p)

        def send_message(self, msg):
            box["msg"] = msg

        def quit(self):
            pass

    monkeypatch.setattr(notify.smtplib, "SMTP_SSL", FakeSMTP)
    r = notify.send_email(db, user.id, "Subj", "text", "<b>html</b>", settings)
    assert r.ok
    assert box["login"] == ("job@gmail.com", "app pass")
    assert box["msg"]["To"] == "job@gmail.com" and box["msg"]["Subject"] == "Subj"


def test_unconfigured_channels_report_it(db, settings):
    user = make_user(db)
    assert not notify.send_email(db, user.id, "s", "t", "h", settings).ok
    assert "Setup" in notify.send_telegram(db, user.id, "t", settings).message


# --- API ----------------------------------------------------------------------------------


def _me(db):
    return db.scalar(select(User).where(User.email == "deva@example.com"))


def test_jobs_api_returns_scores_sorted(authed, db_session_factory, monkeypatch):
    authed.put("/api/preferences", json={
        "roles": [{"title": "Backend Engineer", "synonyms": []}], "stacks": ["Python", "FastAPI"],
        "locations": ["Bengaluru"], "exp_min": 0, "exp_max": 2,
    })  # fmt: skip
    with db_session_factory() as db:
        user = _me(db)
        make_job(db, user, title="Sales Manager", jd="Sell. " * 50)
        make_job(db, user, location="Bangalore")
        make_job(db, user, location="Pune", work_mode="onsite")
        make_job(db, user, location="Remote", work_mode="remote",
                 jd_parsed=READ)  # fmt: skip
        matching.score_user(db, user.id)
    items = authed.get("/api/discovery/jobs").json()["items"]
    scores = [i["score"] for i in items if not i["filtered"]]
    assert scores == sorted(scores, reverse=True)
    assert items[-1]["filtered"] and items[-1]["location"] == "Pune"
    assert items[0]["reasons"]
    hidden = authed.get("/api/discovery/jobs?show_filtered=false&min_score=50").json()
    assert all(not i["filtered"] and i["score"] >= 50 for i in hidden["items"])
    remote = next(i for i in items if i["location"] == "Remote")
    detail = authed.get(f"/api/discovery/jobs/{remote['id']}").json()
    assert detail["parsed"]["required_skills"][0] == "Python" and "hash" not in detail["parsed"]


def test_saving_preferences_rescores(authed, db_session_factory):
    authed.get("/api/preferences")
    with db_session_factory() as db:
        user = _me(db)
        _, match = make_job(db, user)
    body = authed.get("/api/preferences").json()
    body["excluded_companies"] = ["Acme Labs"]
    assert authed.put("/api/preferences", json=body).status_code == 200
    with db_session_factory() as db:
        m = db.scalar(select(Match).where(Match.user_id == _me(db).id))
        assert m.filtered and m.score is not None


def test_status_preview_and_test_send(authed, db_session_factory, settings, monkeypatch):
    authed.put("/api/preferences", json={"stacks": ["Python"], "score_threshold": 10})
    with db_session_factory() as db:
        make_job(db, _me(db), jd_parsed=READ)
        matching.score_user(db, _me(db).id)
    s = authed.get("/api/matching/status").json()
    assert s["scored"] == 1 and s["above_threshold"] == 1
    assert not s["email_ready"] and s["next_digest_at"] and s["digest_due"]
    p = authed.get("/api/matching/digest/preview").json()
    assert p["jobs"] == 1 and "Backend Engineer at Acme Labs" in p["text"]
    subjects = []

    def email(db, uid, subject, *a):
        subjects.append(subject)
        return notify.Sent("email", True, "Emailed")

    monkeypatch.setattr(notify, "send_email", email)
    monkeypatch.setattr(notify, "send_telegram", lambda *a: notify.Sent("telegram", True, "Sent"))
    r = authed.post("/api/matching/digest/test").json()
    assert r["ok"] and subjects[0].startswith("[Test] ")
    with db_session_factory() as db:  # a test doesn't use up the jobs
        assert db.scalar(select(Match)).digested_at is None


def test_tick_runs_discovery_matching_and_digests(db_session_factory, monkeypatch):
    import app.db
    from app import tick
    from app.discovery import run as discovery

    monkeypatch.setattr(app.db, "SessionLocal", db_session_factory)
    monkeypatch.setattr(discovery, "tick", lambda: {"status": "ok", "errors": []})
    with db_session_factory() as db:
        user = make_user(db, notify_telegram=False)
        make_job(db, user, jd_parsed=READ)
    monkeypatch.setattr(notify, "send_email", lambda *a, **k: notify.Sent("email", True, "Emailed"))
    out = tick.tick()
    assert out["scored"] == 1 and out["digests"] == {str(user.id): "1 jobs"}
    assert out["errors"] == []
    with db_session_factory() as db:
        assert db.get(MatchState, user.id).digest_date


def test_now_utc_is_aware():
    assert now_utc().tzinfo is not None


# --- alert snippets -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "site, title", [("naukri", "Python Developer"), ("indeed", "Software Engineer")]
)
def test_alert_job_with_the_right_title_is_listed_as_not_checked(db, settings, site, title):
    """An alert email never lists the skills, so the job can't be a match, but isn't lost."""
    raw = (Path(__file__).parent / "fixtures" / "alerts" / f"{site}.eml").read_bytes()
    item = next(j for j in alerts.parse_alert(raw).jobs if j.title == title)
    user = make_user(
        db,
        roles=[{"title": title}],
        stacks=["React"],
        exp_max=3,
        locations=["Hyderabad", "Bangalore"],
        work_modes=[],
    )
    job, match = make_job(
        db, user, title=item.title, location=item.location, jd=item.snippet, partial=True,
        work_mode=item.work_mode,
    )  # fmt: skip
    matching.score_user(db, user.id)
    assert match.score == 50 and not match.checked and not match.filtered
    assert not any("none of your skills" in r["text"] for r in match.reasons)
    d = digest.build(db, user, db.get(Preference, user.id), settings)
    assert d.match_ids == [] and d.unchecked_ids == [match.id]
    for part in (d.text, d.telegram, d.html):
        assert "Not checked" in part and item.title in part
    # A full description that names other technologies does count as missing skills.
    job.partial, job.jd_text = False, "You'll write Java, Spring Boot and Kafka on AWS."
    db.commit()
    matching.score_user(db, user.id)
    assert match.score < 30


def test_alert_snippets_still_lose_on_title_seniority_and_experience(db):
    user = make_user(db, work_modes=[])

    def score(title, snippet="Acme · Bengaluru"):
        job, _ = make_job(db, user, title=title, jd=snippet, partial=True, work_mode=None)
        return score_job(load_profile(db, user.id), job, db.get(Company, job.company_id))

    assert score("Sales Executive").score == 0
    assert score("Senior Backend Engineer").score < 50
    assert score("Backend Engineer", "Acme · 6-9 Yrs · Bengaluru").filtered
    fit = score("Backend Engineer", "Acme · 1-3 Yrs · Bengaluru")
    assert any("within your band" in r["text"] for r in fit.reasons)


# --- the provider's daily limit -------------------------------------------------------------


def test_automatic_reading_leaves_requests_for_the_user(db, settings, monkeypatch):
    monkeypatch.setattr(llm, "_quotas", {})
    conf = llm.LLMConfig("https://llm.example/v1", "m", "k")
    left = {"n": 60}

    def handler(request):
        left["n"] -= 20
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "{}"}}]},
            headers={
                "x-ratelimit-limit-requests": "100",
                "x-ratelimit-remaining-requests": str(left["n"]),
            },
        )

    assert llm.background_ok(conf)  # nothing known yet
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        llm.chat_json(conf, "s", "u", client=c)
        assert llm.background_ok(conf)  # 40 of 100 left
        llm.chat_json(conf, "s", "u", client=c)
        assert not llm.background_ok(conf)  # 20 left
        user = make_user(db)
        make_job(db, user)
        matching.score_user(db, user.id)
        monkeypatch.setattr(llm, "config_for", lambda *a: conf)
        monkeypatch.setattr(parse, "parse_job", lambda *a: pytest.fail("used the reserve"))
        stats = matching.read_jobs(db, [user], settings, matching.Budget(60), 3)
        assert stats["read"] == 0 and stats["errors"] == []
        monkeypatch.setattr(llm, "QUOTA_STALE_S", -1)
        assert llm.background_ok(conf)  # an old report is checked again


# --- the scoring rules (docs/scoring.md) -----------------------------------------------------


ROLES = [(r, titles.words(r)) for r in ("Software Engineer", "Backend Developer")]


@pytest.mark.parametrize(
    "title, share",
    [
        ("Software Developer", titles.EXACT),
        ("SDE-1 Backend", titles.EXACT),
        ("Back-End Engineer", titles.EXACT),
        ("Member of Technical Staff", titles.EXACT),
        ("Software Engineer - Support Tools", titles.EXACT),
        ("Python Developer", titles.SKILL),
        ("Backend Architect", titles.NEAR),
        ("Software Engineer in Test", titles.OTHER),
        ("Software Sales Engineer", titles.OTHER),
        ("Python Support Engineer", 0),
        ("Accountant", 0),
    ],
)
def test_title_fit(title, share):
    assert titles.fit(ROLES, {"python": "Python"}, title)[0] == share


def test_senior_titles():
    for t in ("Sr. Software Engineer", "SDE III", "SDE 3", "Staff Engineer", "SMTS"):
        assert titles.is_senior(t), t
    for t in ("Software Engineer II", "SDE-1", "Software Engineer"):
        assert not titles.is_senior(t), t


@pytest.mark.parametrize(
    "location, open_",
    [
        ("Remote", True),
        ("Remote - India", True),
        ("Remote, Canada; Remote, India", True),
        ("Remote (APAC)", True),
        ("Remote - Worldwide", True),
        ("Remote - US", False),
        ("Remote - TX", False),
        ("Remote - anywhere in the US", False),
        ("EMEA Remote", False),
        ("Remote - Tier 1", None),
    ],
)
def test_remote_jobs_tied_to_another_country(location, open_):
    assert places.remote_open_to("in", location) is open_


def test_a_remote_job_in_another_country_is_ruled_out(db):
    user = make_user(db)
    us, _ = make_job(db, user, location="Remote - US", work_mode="remote")
    here, _ = make_job(db, user, location="Remote - India", work_mode="remote")
    r = _score(db, user, us)
    assert r.filtered and "another country" in r.reasons[0]["text"]
    assert not _score(db, user, here).filtered


@pytest.mark.parametrize("location", ["India", "Hybrid", "Multiple Locations", ""])
def test_a_location_without_a_city_is_unknown_not_wrong(db, location):
    user = make_user(db)
    job, _ = make_job(db, user, location=location)
    assert not _score(db, user, job).filtered


def _read(db, user, job, **parsed):
    if "required_skills" in parsed:
        parsed = {"core_skills": parsed["required_skills"][:1], **parsed}
    job.jd_parsed = {**READ, "salary": None, **parsed}
    db.commit()
    return _score(db, user, job)


def test_a_perfect_job_scores_100_and_extras_only_order_equal_jobs(db):
    user = make_user(db)
    job, _ = make_job(db, user)
    assert _read(db, user, job, required_skills=["Python"], nice_to_have_skills=[]).score == 100
    db.get(Preference, user.id).include_keywords = ["fintech"]
    db.commit()
    without = _read(db, user, job, required_skills=["Python"], nice_to_have_skills=[])
    job.jd_text += " A fintech company."
    with_it = _read(db, user, job, required_skills=["Python"], nice_to_have_skills=[])
    assert without.score == with_it.score == 100 and without.bonus < with_it.bonus


def test_core_checks_cap_the_score(db):
    user = make_user(db)
    other, _ = make_job(db, user, title="Data Analyst")
    assert _read(db, user, other, required_skills=["Python"]).score == 0
    job, _ = make_job(db, user)
    most_missing = _read(db, user, job, required_skills=["Java", "Spring", "Kafka", "Python"])
    assert most_missing.score <= 35
    senior, _ = make_job(db, user, title="Senior Backend Engineer", jd="Python. " * 40)
    r = _read(db, user, senior, required_skills=["Python"], years_min=None, years_max=None)
    assert r.score <= 45
    # Years that look close don't lift the limit.
    r = _read(db, user, senior, required_skills=["Python"], years_min=2, years_max=5)
    assert r.score <= 45
    r = _read(db, user, job, required_skills=["Python"], students_only=True)
    assert r.score <= 20 and any("current students" in x["text"] for x in r.reasons)


def test_a_snippet_never_outranks_a_read_description(db):
    user = make_user(db)
    snippet, _ = make_job(db, user, jd="Python, FastAPI, PostgreSQL · 0-2 Yrs", partial=True)
    full, _ = make_job(db, user, company="Beta")
    assert _score(db, user, snippet).score == 50 < _read(db, user, full).score


def test_implied_and_alternative_skills():
    have = {"postgresql": "PostgreSQL", "react": "React", "fastapi": "FastAPI"}
    for s in ("SQL", "Python", "JavaScript", "Java / Python / Go", "REST APIs"):
        assert sk.knows(s, have), s
    assert not sk.knows("React Native", have) and not sk.knows("Java / Go", have)
    assert not sk.covers("Python", have)  # resumes never claim an implied skill


def test_pay_counts_only_when_both_sides_are_known(db):
    user = make_user(db, expected_ctc=12)  # lakhs
    job, _ = make_job(db, user)
    pay = {"min": None, "currency": "INR", "period": "year"}
    unknown = _read(db, user, job)
    low = _read(db, user, job, salary={**pay, "max": 600000})
    fine = _read(db, user, job, salary={**pay, "max": 1500000})
    assert low.score == unknown.score == fine.score and low.bonus < fine.bonus
    assert any("tops out below" in r["text"] for r in low.reasons)


def test_years_wordings():
    assert years_from_text("Experience: 3-5 years") == (3, 5)
    assert years_from_text("We are looking for 3+ years of experience") == (3, None)
    text = "Our founders bring 20 years of experience. You have 2-4 years of experience."
    assert years_from_text(text) == (2, 4)


# Postings a Python and React developer should or shouldn't be shown. Each irrelevant one also
# lists skills they know, which once carried it past 60.
SIDE = ["SQL", "Git", "JavaScript"]


@pytest.mark.parametrize(
    "title, core, other, shown",
    [
        ("Software Engineer", ["Python"], ["FastAPI", "PostgreSQL", "Docker", "AWS"], True),
        ("Software Engineer", ["Java / Python / Go"], ["SQL", "Git"], True),
        ("Backend Developer", ["Python", "Django"], ["REST APIs", "SQL", "Redis", "Git"], True),
        ("Software Engineer", ["React", "TypeScript"], ["JavaScript", "HTML", "Git"], True),
        ("Software Engineer - SAP ABAP", ["SAP ABAP"], SIDE, False),
        ("Software Engineer - Salesforce", ["Salesforce", "Apex"], SIDE, False),
        ("Software Engineer", ["Java", "Spring Boot"], [*SIDE, "Docker", "REST APIs"], False),
        ("Software Engineer", ["C#", ".NET"], SIDE, False),
        ("Software Engineer - Android", ["Kotlin", "Android"], SIDE, False),
        ("Software Engineer", ["C++", "Embedded C"], ["RTOS", "Python", "Git"], False),
    ],
)
def test_the_core_skills_decide(db, title, core, other, shown):
    stacks = ["Python", "FastAPI", "React", "JavaScript", "PostgreSQL", "Docker", "Git"]
    user = make_user(
        db, roles=[{"title": "Software Engineer"}, {"title": "Backend Developer"}], stacks=stacks
    )
    job, _ = make_job(db, user, title=title)
    r = _read(db, user, job, required_skills=core + other, core_skills=core, nice_to_have_skills=[])
    assert r.checked and (r.score >= 60) is shown, r.score


def test_related_skills_count_half():
    have = {"javascript": "JavaScript", "fastapi": "FastAPI"}
    assert sk.credit("JavaScript", have) == 1
    assert sk.credit("TypeScript", have) == sk.credit("Django", have) == 0.5
    assert sk.credit("Java", have) == 0


def test_core_skills_are_cleaned():
    out = parse.clean({"required_skills": ["Java", "Git"], "core_skills": ["java", "Spring"]})
    assert out["core_skills"] == ["Java", "Spring"]
    assert out["required_skills"] == ["Spring", "Java", "Git"]
    assert parse.clean({"students_only": "yes"})["students_only"] is False


def test_a_job_without_known_requirements_is_not_checked(db):
    user = make_user(db)
    job, _ = make_job(db, user)
    empty = _read(db, user, job, required_skills=[], core_skills=[], nice_to_have_skills=[])
    assert not empty.checked and empty.score == 50 and empty.source == "ai"
    # Read before core skills were asked for: waits to be read again.
    job.jd_parsed = {**READ, "v": 1}
    old = _score(db, user, job)
    assert not old.checked and old.source == "keywords" and parse.needs_parse(job)


def test_unread_descriptions_are_listed_only_after_a_while_then_can_still_match(db, settings):
    user = make_user(db, notify_telegram=False)
    pref = db.get(Preference, user.id)
    job, match = make_job(db, user, jd="Python, FastAPI and PostgreSQL. " * 10)
    matching.score_user(db, user.id)
    assert match.score == 50 and not match.checked
    assert digest.build(db, user, pref, settings).unchecked_ids == []  # the AI may get to it
    match.created_at = now_utc() - timedelta(days=3)
    db.commit()
    assert digest.build(db, user, pref, settings).unchecked_ids == [match.id]
    match.unchecked_sent_at = now_utc()
    job.jd_parsed = READ
    db.commit()
    matching.score_user(db, user.id)
    d = digest.build(db, user, pref, settings)
    assert d.unchecked_ids == [] and d.match_ids == [match.id]


def test_sending_marks_not_checked_jobs_so_they_are_listed_once(db, settings, monkeypatch):
    user = make_user(db, notify_telegram=False)
    _, match = make_job(db, user, jd="Acme", partial=True)
    matching.score_user(db, user.id)
    monkeypatch.setattr(notify, "send_email", lambda *a: notify.Sent("email", True, "Emailed"))
    assert digest.run_all(db, settings)[user.id]["jobs"] == 1
    assert match.unchecked_sent_at is not None and match.digested_at is None
    assert digest.build(db, user, db.get(Preference, user.id), settings).unchecked_ids == []


def test_read_jobs_do_not_crowd_out_unread_ones(db):
    user = make_user(db)
    for i in range(5):
        make_job(db, user, company=f"Read {i}", jd_parsed=READ)
    unread, _ = make_job(db, user, company="Unread")
    matching.score_user(db, user.id)
    assert unread.id in [j.id for j, _ in matching._to_read(db, user.id, limit=1)]
