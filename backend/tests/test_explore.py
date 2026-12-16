"""Proactive discovery: job-site searches, explored boards and the startup list (DISC-8..10)."""

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.discovery import explore, feeds
from app.discovery import run as discovery
from app.discovery.http import Refused, make_client
from app.discovery.store import aware, get_company, now_utc
from app.matching.score import load_profile
from app.models import (
    Company,
    Credential,
    Job,
    JobSource,
    Match,
    Preference,
    SourceState,
    User,
    Watch,
)
from app.security import encrypt_secret
from tests.test_discovery import FakeBoards

FEEDS = Path(__file__).parent / "fixtures" / "feeds"


def feed(name: str):
    return json.loads((FEEDS / f"{name}.json").read_text())


class FakeWeb(FakeBoards):
    """The ATS boards of test_discovery, plus the job-search APIs and the startup list."""

    def __init__(self):
        super().__init__()
        self.answers: dict[str, httpx.Response] = {}  # host -> forced answer (errors)

    def handler(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host in self.answers:
            self.calls.append(str(request.url))
            return self.answers[host]
        if host == "api.adzuna.com":
            self.calls.append(str(request.url))
            return httpx.Response(200, json=feed("adzuna"))
        if host == "jooble.org":
            self.calls.append(str(request.url))
            return httpx.Response(200, json=feed("jooble"))
        if host == "himalayas.app":
            self.calls.append(str(request.url))
            return httpx.Response(200, json=feed("himalayas"))
        if host == "raw.githubusercontent.com":
            self.calls.append(str(request.url))
            return httpx.Response(200, json=feed("startups"))
        return super().handler(request)


@pytest.fixture
def web():
    return FakeWeb()


@pytest.fixture
def db(db_session_factory):
    with db_session_factory() as session:
        yield session


def seeker_user(db, settings, email="deva@example.com", keys=True, **pref) -> User:
    user = User(email=email, password_hash="x")
    db.add(user)
    db.flush()
    values = dict(
        roles=[{"title": "Backend Engineer", "synonyms": ["Backend Developer"]}],
        locations=["Bengaluru", "Pune"],
        work_modes=[],
        exp_min=0,
        exp_max=3,
    )
    values.update(pref)
    db.add(Preference(user_id=user.id, **values))
    if keys:
        db.add(
            Credential(
                user_id=user.id,
                kind="adzuna",
                settings={"app_id": "id1"},
                secret_encrypted=encrypt_secret("key1", settings),
            )
        )
        db.add(
            Credential(
                user_id=user.id,
                kind="jooble",
                settings={"host": "jooble.org"},
                secret_encrypted=encrypt_secret("jkey", settings),
            )
        )
    db.commit()
    return user


def inbox(db, user) -> dict[str, str]:
    rows = db.execute(
        select(Job.title, Company.name, Match.via)
        .join(Match, Match.job_id == Job.id)
        .join(Company, Company.id == Job.company_id)
        .where(Match.user_id == user.id)
    ).all()
    return {f"{c}: {t}": via for t, c, via in rows}


# --- feeds ---------------------------------------------------------------------------------


def test_feeds_read_each_api(web):
    q = feeds.Query("Backend Engineer", "Bengaluru", "in")
    with web.client() as c:
        adz = feeds.adzuna_search(q, "id1", "key1", c)
        joo = feeds.jooble_search(q, "jkey", "", c)
        him = feeds.himalayas_search(q, c)
        startups = feeds.hiring_startups(c)
    assert adz[0].title == "Backend Developer (Python)"
    assert adz[0].company == "Finlo Payments Pvt Ltd"
    assert adz[0].location == "Bengaluru, Karnataka" and adz[0].partial
    assert adz[0].posted_at.year == 2026
    adz_call = next(u for u in web.calls if "adzuna" in u)
    assert "/jobs/in/search/1" in adz_call and "where=Bengaluru" in adz_call
    assert "what=Backend+Engineer" in adz_call and "max_days_old=7" in adz_call
    assert joo[0].company == "Kitebox Labs" and "backend developer" in joo[0].snippet
    assert "<b>" not in joo[0].snippet
    assert "jooble.org/api/jkey" in next(u for u in web.calls if "jooble" in u)
    assert him[0].work_mode == "remote" and not him[0].partial
    assert him[0].location == "Remote (India)"
    assert him[0].url.startswith("https://jobs.ashbyhq.com/zentro/")
    assert "country=IN" in next(u for u in web.calls if "himalayas" in u)
    assert [s.name for s in startups] == ["Finlo", "Faraway Robotics", "Anywhere Labs"]


@pytest.mark.parametrize(
    ("code", "error", "words"),
    [(429, feeds.FeedQuotaError, "limit"), (403, feeds.FeedError, "rejected the API key")],
)
def test_feed_errors(web, code, error, words):
    web.answers["api.adzuna.com"] = httpx.Response(code, json={})
    with web.client() as c, pytest.raises(error, match=words):
        feeds.adzuna_search(feeds.Query("x"), "id", "key", c)


def test_adzuna_refuses_unknown_country(web):
    with web.client() as c, pytest.raises(feeds.FeedError, match="country"):
        feeds.adzuna_search(feeds.Query("x", country="zz"), "id", "key", c)


def test_client_never_requests_bot_policed_sites():
    with make_client() as c, pytest.raises(Refused):
        c.get("https://www.linkedin.com/jobs/view/123")
    with make_client() as c, pytest.raises(Refused):
        c.get("https://in.indeed.com/viewjob?jk=1")


# --- the relevance gate ---------------------------------------------------------------------


def test_title_and_hard_filters_decide_what_joins_the_inbox(db, settings):
    user = seeker_user(db, settings, keys=False)
    p = load_profile(db, user.id)
    assert explore.fits(p, "Backend Developer (Python)", "Bengaluru", None, "", "X")
    assert explore.fits(p, "Sr. Backend Engineer", "Pune, India", None, "", "X")
    assert not explore.fits(p, "Senior Sales Manager", "Bengaluru", None, "", "X")
    assert not explore.fits(p, "Backend Engineer", "Chennai", None, "", "X")  # location
    assert explore.fits(p, "Backend Engineer", "Remote", "remote", "", "X")
    assert not explore.fits(p, "Backend Engineer", "Pune", None, "5+ years of experience", "X")

    generic = seeker_user(
        db, settings, email="b@example.com", keys=False,
        roles=[{"title": "Software Engineer", "synonyms": []}],
    )  # fmt: skip
    g = load_profile(db, generic.id)
    assert explore.fits(g, "Software Engineer - Platform", "Pune", None, "", "X")
    assert not explore.fits(g, "Senior Data Engineer", "Pune", None, "", "X")

    no_roles = seeker_user(db, settings, email="c@example.com", keys=False, roles=[])
    assert not explore.fits(load_profile(db, no_roles.id), "Backend Engineer", "Pune", None, "", "")


# --- searches (DISC-8) ----------------------------------------------------------------------


def test_searches_add_fitting_jobs_once_a_day(db, settings, web):
    user = seeker_user(db, settings)
    with web.client() as c:
        out = explore.run_searches(db, user, settings, c, explore.Seekers())
    assert out["adzuna"]["queries"] == 2  # one role x Bengaluru, Pune
    assert out["jooble"]["queries"] == 2
    assert out["himalayas"]["queries"] == 1  # remote jobs, searched once per role
    assert inbox(db, user) == {
        "Finlo Payments Pvt Ltd: Backend Developer (Python)": "search",
        "Paytrail: Backend Engineer": "search",
        "Kitebox Labs: Backend Developer": "search",
        "Zentro: Backend Engineer": "search",
    }
    # An apply link to a company's ATS board gives the company its board, so it's explored.
    paytrail = db.scalar(select(Company).where(Company.name == "Paytrail"))
    assert (paytrail.ats, paytrail.board_token) == ("lever", "paytrail")
    assert paytrail.found_via == "search"
    zentro = db.scalar(select(Company).where(Company.name == "Zentro"))
    assert zentro.ats == "ashby"
    src = db.scalar(select(JobSource).where(JobSource.site == "himalayas"))
    assert src.source == "search" and src.user_id == user.id
    # Himalayas sends the whole description.
    assert not db.get(Job, src.job_id).partial

    state = db.scalar(select(SourceState).where(SourceState.source == "adzuna"))
    assert state.last_ok and state.added == 2 and "2 searches" in state.last_message
    assert aware(state.next_run_at) > now_utc() + timedelta(hours=23)
    calls = len(web.calls)
    with web.client() as c:
        assert explore.run_searches(db, user, settings, c, explore.Seekers()) == {}
    assert len(web.calls) == calls  # not due again today


def test_search_without_keys_uses_only_himalayas(db, settings, web):
    user = seeker_user(db, settings, keys=False)
    with web.client() as c:
        out = explore.run_searches(db, user, settings, c, explore.Seekers())
    assert "Setup page" in out["adzuna"]["skipped"]
    assert out["himalayas"]["added"] == 1
    assert not any("adzuna" in u or "jooble" in u for u in web.calls)
    state = db.scalar(select(SourceState).where(SourceState.source == "jooble"))
    assert state.last_ok is None and "Jooble key" in state.last_message


def test_onsite_only_users_skip_remote_search(db, settings, web):
    user = seeker_user(db, settings, keys=False, work_modes=["onsite"])
    with web.client() as c:
        out = explore.run_searches(db, user, settings, c, explore.Seekers())
    assert "remote" in out["himalayas"]["skipped"]


def test_search_quota_waits_half_a_day(db, settings, web):
    user = seeker_user(db, settings)
    web.answers["api.adzuna.com"] = httpx.Response(429)
    with web.client() as c:
        out = explore.run_searches(db, user, settings, c, explore.Seekers())
    assert "limit" in out["adzuna"]["error"]
    assert out["jooble"]["added"] == 1  # the others carry on
    state = db.scalar(select(SourceState).where(SourceState.source == "adzuna"))
    assert state.last_ok is False
    wait = aware(state.next_run_at) - now_utc()
    assert timedelta(hours=11) < wait <= timedelta(hours=12)


def test_search_off_and_dismissed_jobs_stay_out(db, settings, web):
    off = seeker_user(db, settings, email="off@example.com", discover_search=False)
    with web.client() as c:
        assert explore.run_searches(db, off, settings, c, explore.Seekers()) == {}
    user = seeker_user(db, settings)
    with web.client() as c:
        explore.run_searches(db, user, settings, c, explore.Seekers())
    for m in db.scalars(select(Match).where(Match.user_id == user.id)):
        m.status = "dismissed"
    db.execute(SourceState.__table__.update().values(next_run_at=None))
    db.commit()
    with web.client() as c:
        out = explore.run_searches(db, user, settings, c, explore.Seekers())
    assert out["adzuna"]["added"] == 0
    assert {m.status for m in db.scalars(select(Match).where(Match.user_id == user.id))} == {
        "dismissed"
    }


# --- explore (DISC-9) -----------------------------------------------------------------------


def test_explored_boards_add_only_fitting_jobs(db, settings, web):
    watcher = seeker_user(db, settings, email="w@example.com", keys=False)
    explorer = seeker_user(db, settings, keys=False)
    off = seeker_user(db, settings, email="off@example.com", keys=False, discover_explore=False)
    acme = get_company(db, "Acme Labs", "greenhouse", "acmelabs")
    db.add(Watch(user_id=watcher.id, company_id=acme.id))
    db.commit()
    with web.client() as c:
        stats = discovery.poll_company(db, acme, c)
    assert stats["explored"] == 1
    # The watcher gets every posting; the explorer the one that fits; the other user none.
    assert inbox(db, watcher) == {
        "Acme Labs: Backend Engineer": "watch",
        "Acme Labs: Frontend Engineer (Remote)": "watch",
    }
    assert inbox(db, explorer) == {"Acme Labs: Backend Engineer": "explore"}
    assert inbox(db, off) == {}


def test_hourly_run_explores_unwatched_boards_and_seeds_startups(db, settings, web):
    user = seeker_user(db, settings, keys=False)
    get_company(db, "Paytrail", "lever", "paytrail")  # seen somewhere, nobody watches it
    db.commit()
    # Finlo's careers page links to its Greenhouse board.
    web.pages["https://finlo.example/careers"] = (
        200,
        '<a href="https://boards.greenhouse.io/acmelabs">Open roles</a>',
    )
    with web.client() as c:
        result = discovery.run(db, settings, 300, client=c)
    assert result["errors"] == []
    # Paytrail was known; Finlo's board was found by this run's probe and read straight away.
    assert {"Paytrail", "Finlo"} <= set(result["explored"])
    assert result["startups"] == {"new_companies": 2}
    seeded = {c.name: c for c in db.scalars(select(Company).where(Company.found_via == "startups"))}
    assert set(seeded) == {"Finlo", "Anywhere Labs"}  # India, and fully remote
    assert (seeded["Finlo"].ats, seeded["Finlo"].board_token) == ("greenhouse", "acmelabs")
    assert seeded["Anywhere Labs"].ats is None and seeded["Anywhere Labs"].ats_checked_at
    state = db.scalar(select(SourceState).where(SourceState.source == "startups"))
    assert state.last_ok and "2 hiring startups" in state.last_message
    # Software Engineer - Platform (Pune) doesn't fit "Backend Engineer"; Zentro's SDE II in
    # Hyderabad is outside the user's cities. The Himalayas search found Zentro's backend job.
    got = inbox(db, user)
    assert "Paytrail: Software Engineer - Platform" not in got
    assert got.get("Zentro: Backend Engineer") == "search"

    assert got["Finlo: Backend Engineer"] == "explore"
    assert "Finlo: Frontend Engineer (Remote)" not in got

    # Next run: boards were read today, and the startup list waits a week.
    calls = len(web.calls)
    with web.client() as c:
        again = discovery.run(db, settings, 300, client=c)
    assert again["startups"] == {} and again["explored"] == {}
    assert not any("githubusercontent" in u for u in web.calls[calls:])


def test_tick_reports_proactive_counts(db, settings, web, monkeypatch, db_session_factory):
    import app.db

    seeker_user(db, settings)
    monkeypatch.setattr(app.db, "SessionLocal", db_session_factory)
    monkeypatch.setattr(discovery, "get_settings", lambda: settings)
    monkeypatch.setattr(discovery, "make_client", web.client)
    out = discovery.tick()
    assert out["search_jobs"] == 4 and out["startups_added"] == 2
    assert out["errors"] == []


# --- API ------------------------------------------------------------------------------------


def test_preferences_status_and_labels(client, db_session_factory, settings, web, monkeypatch):
    from app.routers import discovery as discovery_router
    from tests.conftest import register

    me = register(client)
    pref = client.get("/api/preferences").json()
    assert pref["discover_search"] and pref["discover_explore"] and pref["search_country"] == "in"
    body = {
        **pref,
        "roles": [{"title": "Backend Engineer", "synonyms": []}],
        "locations": ["Bengaluru"],
        "search_country": "IN",
    }
    r = client.put("/api/preferences", json=body)
    assert r.status_code == 200 and r.json()["search_country"] == "in"
    assert client.put("/api/preferences", json={**body, "search_country": "ind"}).status_code == 422

    with db_session_factory() as db:
        user = db.get(User, me["id"])
        with web.client() as c:
            explore.run_searches(db, user, settings, c, explore.Seekers())
    status = client.get("/api/discovery/status").json()
    by = {s["source"]: s for s in status["sources"]}
    assert set(by) == {"adzuna", "jooble", "himalayas", "startups"}
    assert by["adzuna"]["needs_key"] and not by["adzuna"]["has_key"]
    assert by["himalayas"]["last_ok"] and by["himalayas"]["added"] == 1
    assert status["explore"]["jobs"] == 1

    jobs = client.get("/api/discovery/jobs").json()["items"]
    assert jobs[0]["via"] == "search"
    assert jobs[0]["sources"][0]["label"] == "Himalayas search"

    # Zentro's board came from the apply link: it's suggested for the watch list.
    sugg = client.get("/api/discovery/suggestions").json()
    assert [(s["company"]["name"], s["found_via"]) for s in sugg] == [("Zentro", "search")]

    monkeypatch.setattr(discovery_router, "make_client", web.client)
    monkeypatch.setattr(discovery, "make_client", web.client)
    discovery_router._last_run.clear()
    r = client.post("/api/discovery/run")
    assert r.status_code == 200


def test_job_search_connection_test(authed, web, monkeypatch):
    from app import connections

    real = connections.test_job_search
    monkeypatch.setattr(
        connections,
        "test_job_search",
        lambda *a, **k: real(*a, **{**k, "client": web.client()}),
    )
    r = authed.put("/api/setup/connections/adzuna", json={"settings": {"app_id": "id1"}})
    assert r.status_code == 200
    res = authed.post("/api/setup/connections/adzuna/test").json()
    assert not res["ok"] and "app key" in res["message"]
    authed.put("/api/setup/connections/adzuna", json={"settings": {"app_id": "id1"}, "secret": "k"})
    res = authed.post("/api/setup/connections/adzuna/test").json()
    assert res["ok"] and "found 3 jobs" in res["message"]
    steps = {s["key"]: s["done"] for s in authed.get("/api/setup/steps").json()}
    assert steps["adzuna_key"] is True
