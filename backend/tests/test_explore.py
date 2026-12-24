"""Proactive discovery: job-site searches, explored boards and the startup list (DISC-8..10)."""

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.discovery import ats, explore, feeds
from app.discovery import run as discovery
from app.discovery.http import Refused, Robots, make_client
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
        self.listed: list[dict] = []  # the company list
        self.listed_jobs = "company,platform,jobId,title,locations\n"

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
            if request.url.path.endswith("/companies.json"):
                return httpx.Response(200, json=self.listed)
            if request.url.path.endswith("/jobs.csv"):
                return httpx.Response(200, text=self.listed_jobs)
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
    assert set(by) == {"adzuna", "jooble", "himalayas", "startups", "companies"}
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


# --- company list ---------------------------------------------------------------------------


def test_company_list_adds_companies_hiring_in_the_country(db, settings, web):
    user = seeker_user(db, settings, keys=False)
    seeker_user(db, settings, email="off@example.com", keys=False, discover_startups=False)
    get_company(db, "Paytrail", "lever", "paytrail")  # already known
    get_company(db, "Acme Labs")  # known from an alert, without a board
    db.commit()
    web.listed = [
        {"name": "Acme Labs", "platform": "greenhouse", "slug": "acmelabs"},
        {"name": "Paytrail", "platform": "lever", "slug": "paytrail"},
        {"name": "Elsewhere", "platform": "ashby", "slug": "elsewhere"},
        {"name": "Unread", "platform": "personio", "slug": "unread"},
        {
            "name": "Megacorp",
            "platform": "workday",
            "workday": {"tenant": "megacorp", "site": "Careers", "shard": "wd5"},
        },
    ]
    web.listed_jobs = (
        "company,platform,jobId,title,locations\n"
        'Acme Labs,greenhouse,1,"Engineer, ""Core""","New York, Bangalore"\n'
        "Paytrail,lever,2,Engineer,Pune\n"
        "Elsewhere,ashby,3,Engineer,Indianapolis\n"
        "Unread,personio,4,Engineer,Mumbai\n"
        "Megacorp,workday,/job/India---Hyderabad/Engineer_JR1,Engineer,5 Locations\n"
    )
    seekers = explore.Seekers()
    with web.client() as c:
        users = list(db.scalars(select(User)))
        assert explore.seed_companies(db, users, c, seekers) == {"new_companies": 2}
        assert explore.seed_companies(db, users, c, seekers) == {}  # weekly
    rows = {c.name: (c.ats, c.board_token, c.found_via) for c in db.scalars(select(Company))}
    assert rows == {
        "Paytrail": ("lever", "paytrail", ""),
        "Acme Labs": ("greenhouse", "acmelabs", "companies"),
        "Megacorp": ("workday", "megacorp.wd5/Careers", "companies"),
    }
    state = db.scalar(
        select(SourceState).where(SourceState.source == "companies", SourceState.user_id == user.id)
    )
    assert state.last_ok and state.last_message.startswith("3 companies hiring")


def test_company_list_failure_backs_off(db, settings, web):
    user = seeker_user(db, settings, keys=False)
    web.answers["raw.githubusercontent.com"] = httpx.Response(500)
    with web.client() as c:
        assert "HTTP 500" in explore.seed_companies(db, [user], c, explore.Seekers())["error"]
    state = db.scalar(select(SourceState).where(SourceState.source == "companies"))
    assert state.last_ok is False and state.fail_count == 1


def test_unwatched_board_stores_only_fitting_postings(db, settings, web):
    seeker_user(db, settings, keys=False)
    acme = get_company(db, "Acme Labs", "greenhouse", "acmelabs")
    db.commit()
    with web.client() as c:
        stats = discovery.poll_company(db, acme, c)
        assert stats["found"] == 2 and stats["new"] == 1
        assert [j.title for j in db.scalars(select(Job))] == ["Backend Engineer"]
        # Once someone watches it, the rest is stored too.
        watcher = seeker_user(db, settings, email="w@example.com", keys=False)
        db.add(Watch(user_id=watcher.id, company_id=acme.id))
        db.commit()
        assert discovery.poll_company(db, acme, c)["new"] == 1


# --- Workday ----------------------------------------------------------------------------------


class FakeWorkday:
    """One Workday site: 45 postings in India and one abroad, 20 to a page, country filter."""

    def __init__(self, country_filter=True):
        self.india = [
            {
                "title": "Backend Engineer" if n == 0 else f"Accountant {n}",
                "externalPath": f"/job/India-Bengaluru/Role_JR{n}",
                "locationsText": "2 Locations" if n == 0 else "India - Bengaluru",
                "postedOn": "Posted 3 Days Ago",
            }
            for n in range(45)
        ]
        self.abroad = [
            {"title": "Clerk", "externalPath": "/job/Ohio/Clerk_JR99", "locationsText": "Ohio"}
        ]
        self.country_filter = country_filter
        self.gone: set[str] = set()
        self.bodies: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        base = "/wday/cxs/megacorp/Careers"
        assert request.url.host == "megacorp.wd5.myworkdayjobs.com"
        if request.method == "GET":
            path = request.url.path.removeprefix(base)
            job = next((j for j in self.india + self.abroad if j["externalPath"] == path), None)
            if job is None or path in self.gone:
                return httpx.Response(404, json={})
            info = {
                "title": job["title"],
                "location": "India - Bengaluru",
                "additionalLocations": ["Pune, India"],
                "jobDescription": "<p>Python and SQL.</p>",
                "externalUrl": f"https://megacorp.wd5.myworkdayjobs.com/Careers{path}",
            }
            return httpx.Response(
                200,
                json={"jobPostingInfo": info, "hiringOrganization": {"name": "9 Mega Pvt Ltd"}},
            )
        body = json.loads(request.content)
        self.bodies.append(body)
        assert body["limit"] == 20
        jobs = self.india if body["appliedFacets"] else self.india + self.abroad
        jobs = [j for j in jobs if j["externalPath"] not in self.gone]
        facets = [
            {
                "facetParameter": "locationMainGroup",
                "values": [
                    {
                        "facetParameter": "locationCountry",
                        "values": [
                            {"descriptor": "India", "id": "in1"},
                            {"descriptor": "United States of America", "id": "us1"},
                        ],
                    },
                    {
                        "facetParameter": "locations",
                        "values": [{"descriptor": "Bengaluru, India", "id": "blr"}],
                    },
                ],
            }
        ]
        at = body["offset"]
        return httpx.Response(
            200,
            json={
                "total": len(jobs) if at == 0 else 0,
                "jobPostings": jobs[at : at + 20],
                "facets": facets if self.country_filter else [],
            },
        )

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


WD_TOKEN = "megacorp.wd5/Careers"


@pytest.mark.parametrize(
    "url, job",
    [
        ("https://megacorp.wd5.myworkdayjobs.com/en-US/Careers", None),
        (
            "https://megacorp.wd5.myworkdayjobs.com/Careers/job/India-Pune/SDE_JR1/apply",
            "job/India-Pune/SDE_JR1",
        ),
        (
            "https://megacorp.wd5.myworkdayjobs.com/wday/cxs/megacorp/Careers/job/X/SDE_JR1",
            "job/X/SDE_JR1",
        ),
    ],
)
def test_workday_links(url, job):
    ref = ats.parse_ats_url(url)
    assert (ref.ats, ref.token, ref.job_id) == ("workday", WD_TOKEN, job)
    assert ref.label == "Megacorp"


def test_workday_board_is_narrowed_to_the_country():
    wd = FakeWorkday()
    with wd.client() as c:
        jobs = ats.fetch_board("workday", WD_TOKEN, c, explore.in_country("in"))
        assert len(jobs) == 45 and jobs.complete is False
        assert wd.bodies[-1]["appliedFacets"] == {"locationCountry": ["in1"]}
        assert jobs[0].location == "" and jobs[1].location == "Bengaluru, India"
        assert jobs[0].posted_at is not None
        one = ats.fetch_one("workday", WD_TOKEN, jobs[1].external_id, c)
        assert one.company == "" and one.location == "Bengaluru, India / Pune, India"
        everything = ats.fetch_board("workday", WD_TOKEN, c)
        assert len(everything) == 46 and everything.complete is True


def test_workday_poll_fills_descriptions_and_closes_what_is_gone(db, settings):
    seeker_user(db, settings, keys=False)
    company = get_company(db, "Megacorp", "workday", WD_TOKEN)
    db.commit()
    wd = FakeWorkday()
    with wd.client() as c:
        assert discovery.poll_company(db, company, c)["new"] == 1
        job = db.scalar(select(Job))
        assert job.partial and job.location == ""
        assert discovery.fill_jds(db, c, Robots(c), discovery.Budget(30), 5) == 1
        assert not job.partial and "Python" in job.jd_text
        assert job.location == "Bengaluru, India / Pune, India"

        # Missing from a partly read board, but still there when looked up: stays open.
        path = "/job/India-Bengaluru/Role_JR0"
        wd.india[0]["title"] = "Backend Engineer"
        wd.abroad.append(wd.india.pop(0))
        assert discovery.poll_company(db, company, c)["closed"] == 0
        wd.gone.add(path)
        assert discovery.poll_company(db, company, c)["closed"] == 1
        assert job.closed_at is not None
