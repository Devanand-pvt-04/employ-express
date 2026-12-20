"""Milestone 3: ATS adapters, alert email parsers, dedupe, watch list, suggestions, manual add."""

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.discovery import alerts, ats, jd
from app.discovery import run as discovery
from app.discovery.store import Seen, get_company, now_utc, upsert_job
from app.discovery.text import dedupe_key, html_to_text, normalize_location
from app.models import (
    Application,
    Company,
    Credential,
    Job,
    JobSource,
    MailCursor,
    Match,
    User,
    Watch,
)
from app.routers import discovery as discovery_router
from app.security import encrypt_secret

FIX = Path(__file__).parent / "fixtures"


def board(name: str):
    return json.loads((FIX / "boards" / f"{name}.json").read_text())


def eml(name: str) -> bytes:
    return (FIX / "alerts" / f"{name}.eml").read_bytes()


class FakeBoards:
    """Answers the ATS APIs from fixtures. `boards` maps (ats, token) to the JSON to serve."""

    def __init__(self):
        self.boards: dict[tuple[str, str], object] = {
            ("greenhouse", "acmelabs"): board("greenhouse"),
            ("lever", "paytrail"): board("lever"),
            ("ashby", "zentro"): board("ashby"),
            ("workable", "kitebox"): board("workable"),
            ("smartrecruiters", "Bigcorp"): board("smartrecruiters"),
        }
        self.pages: dict[str, tuple[int, str]] = {}
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.calls.append(url)
        host, path = request.url.host, request.url.path
        parts = [p for p in path.split("/") if p]
        if url.split("?")[0] in self.pages:
            code, body = self.pages[url.split("?")[0]]
            return httpx.Response(code, text=body, headers={"content-type": "text/html"})
        if path == "/robots.txt":
            return httpx.Response(404)
        if host == "boards-api.greenhouse.io":
            token = parts[2]
            data = self.boards.get(("greenhouse", token))
            if data is None:
                return httpx.Response(404, json={"status": 404})
            if len(parts) == 3:
                return httpx.Response(200, json={"name": "Acme Labs", "content": ""})
            if len(parts) == 5:
                job = next((j for j in data["jobs"] if str(j["id"]) == parts[4]), None)
                return httpx.Response(200, json=job) if job else httpx.Response(404)
            return httpx.Response(200, json=data)
        if host == "api.lever.co":
            data = self.boards.get(("lever", parts[2]))
            return httpx.Response(200, json=data) if data is not None else httpx.Response(404)
        if host == "api.ashbyhq.com":
            data = self.boards.get(("ashby", parts[2]))
            return httpx.Response(200, json=data) if data is not None else httpx.Response(404)
        if host == "apply.workable.com":
            data = self.boards.get(("workable", parts[4]))
            return httpx.Response(200, json=data) if data is not None else httpx.Response(404)
        if host == "api.smartrecruiters.com":
            data = self.boards.get(("smartrecruiters", parts[2]))
            if data is None:
                return httpx.Response(200, json={"content": [], "totalFound": 0})
            if len(parts) == 5:
                return httpx.Response(200, json=board("smartrecruiters_one"))
            return httpx.Response(200, json=data)
        return httpx.Response(404)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler), follow_redirects=True)


@pytest.fixture
def boards(monkeypatch):
    fake = FakeBoards()
    monkeypatch.setattr(discovery_router, "make_client", fake.client)
    monkeypatch.setattr(discovery, "make_client", fake.client)
    return fake


@pytest.fixture
def db(db_session_factory):
    with db_session_factory() as session:
        yield session


def make_user(db, email="deva@example.com") -> User:
    user = User(email=email, password_hash="x")
    db.add(user)
    db.commit()
    return user


# --- text ---------------------------------------------------------------------------------


def test_dedupe_key_normalizes_company_title_and_city():
    a = dedupe_key("Acme Labs Pvt. Ltd.", "Sr. Backend Engineer (Remote)", "Bangalore, India")
    b = dedupe_key("ACME LABS", "Senior Backend Engineer", "Bengaluru")
    assert a == b == "acme labs|senior backend engineer|bengaluru"
    assert normalize_location("Remote - India") == "remote"
    assert normalize_location("Gurgaon, Haryana") == "gurugram"
    assert dedupe_key("Paytrail Technologies India Pvt Ltd", "SDE", "") == (
        "paytrail|software development engineer|"
    )


def test_html_to_text_handles_escaped_html():
    text = html_to_text("&lt;p&gt;Hi&lt;/p&gt;&lt;ul&gt;&lt;li&gt;One&lt;/li&gt;&lt;/ul&gt;")
    assert text == "Hi\n\n- One"


# --- ATS links and adapters ---------------------------------------------------------------


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://boards.greenhouse.io/acmelabs", ("greenhouse", "acmelabs", None)),
        ("https://job-boards.greenhouse.io/acmelabs/jobs/4012345", ("greenhouse", "acmelabs", "4012345")),
        ("https://boards.greenhouse.io/embed/job_app?for=acmelabs&token=77", ("greenhouse", "acmelabs", "77")),
        ("https://jobs.lever.co/paytrail/5f1c2a3b-0000/apply", ("lever", "paytrail", "5f1c2a3b-0000")),
        ("https://jobs.ashbyhq.com/zentro", ("ashby", "zentro", None)),
        ("https://apply.workable.com/kitebox/j/AB12CD34EF/", ("workable", "kitebox", "AB12CD34EF")),
        ("https://kitebox.workable.com/", ("workable", "kitebox", None)),
        ("https://jobs.smartrecruiters.com/Bigcorp/744000012345678-java-developer", ("smartrecruiters", "Bigcorp", "744000012345678")),
        ("https://example.com/careers", None),
    ],
)  # fmt: skip
def test_parse_ats_url(url, expected):
    ref = ats.parse_ats_url(url)
    assert (ref and (ref.ats, ref.token, ref.job_id)) == expected


def test_find_ats_in_careers_page():
    page = '<iframe src="https://boards.greenhouse.io/embed/job_board?for=acmelabs"></iframe>'
    ref = ats.find_ats_in_html(page)
    assert (ref.ats, ref.token) == ("greenhouse", "acmelabs")
    page = '<a href="https://jobs.lever.co/paytrail/abc">Role</a><a href="https://jobs.lever.co/paytrail">All</a>'
    assert ats.find_ats_in_html(page).token == "paytrail"
    assert ats.find_ats_in_html("<p>No board</p>") is None


def test_adapters_read_each_board():
    fake = FakeBoards()
    with fake.client() as client:
        gh = ats.fetch_board("greenhouse", "acmelabs", client)
        assert [j.title for j in gh] == ["Backend Engineer", "Frontend Engineer (Remote)"]
        assert "- FastAPI" in gh[0].jd_text and gh[0].location == "Bengaluru, India"
        assert gh[1].work_mode == "remote"

        lv = ats.fetch_board("lever", "paytrail", client)[0]
        assert lv.work_mode == "hybrid" and "Kubernetes" in lv.jd_text and lv.posted_at

        ab = ats.fetch_board("ashby", "zentro", client)
        assert len(ab) == 1  # unlisted jobs are skipped
        assert ab[0].location == "Hyderabad, Bengaluru" and ab[0].work_mode == "onsite"

        wk = ats.fetch_board("workable", "kitebox", client)[0]
        assert wk.external_id == "AB12CD34EF" and wk.work_mode == "remote"
        assert wk.location == "Chennai, Tamil Nadu, India" and "Django" in wk.jd_text

        sr = ats.fetch_board("smartrecruiters", "Bigcorp", client)[0]
        assert sr.partial and sr.work_mode == "hybrid"
        full = ats.fetch_one("smartrecruiters", "Bigcorp", sr.external_id, client)
        assert "Spring Boot" in full.jd_text and not full.partial

        with pytest.raises(ats.BoardNotFound):
            ats.fetch_board("lever", "nope", client)


def test_probe_finds_board_by_company_name():
    fake = FakeBoards()
    with fake.client() as client:
        ref = ats.probe_board("Acme Labs Pvt Ltd", client)
        assert (ref.ats, ref.token) == ("greenhouse", "acmelabs")
        ref = ats.probe_board("Paytrail", client)
        assert (ref.ats, ref.token) == ("lever", "paytrail")
        assert ats.probe_board("Nobody Inc", client) is None


# --- alert emails -------------------------------------------------------------------------


def _jobs(name):
    alert = alerts.parse_alert(eml(name))
    return alert, [(j.site, j.external_id, j.title, j.company, j.location) for j in alert.jobs]


def test_linkedin_alert():
    alert, jobs = _jobs("linkedin")
    assert alert.site == "linkedin"
    assert jobs == [
        ("linkedin", "3912345678", "Backend Engineer", "Acme Labs", "Bengaluru, Karnataka, India"),
        ("linkedin", "3998765432", "Software Engineer II, Payments",
         "Paytrail Technologies Pvt Ltd", "Bengaluru (Hybrid)"),
    ]  # fmt: skip
    assert alert.jobs[0].url == "https://www.linkedin.com/jobs/view/3912345678/"
    assert "[JOB 1]" in alert.text_for_ai


def test_naukri_alert_skips_experience_and_salary_lines():
    alert, jobs = _jobs("naukri")
    assert alert.site == "naukri"
    assert jobs == [
        ("naukri", "101225501234", "Python Developer", "Zentro", "Hyderabad"),
        ("naukri", "091225009876", "Backend Developer",
         "Kitebox Technologies Private Limited", "Chennai"),
    ]  # fmt: skip
    assert "?" not in alert.jobs[0].url


def test_naukri_cards_linked_as_a_whole_with_jd_links():
    """Real Naukri alerts link to /jd/job-listings-... and wrap each card in one link, so the
    title often comes from the link's slug."""
    alert, jobs = _jobs("naukri_top_openings")
    assert alert.site == "naukri"
    assert jobs == [
        ("naukri", "161226500111", "Full Stack Developer", "Brightloop Technologies", "Bengaluru"),
        ("naukri", "151226004422", "Intern Software Development", "Quanta Labs", "Pune(Hybrid)"),
        ("naukri", "141226907788", "React Developer", "PixelMint", "Chennai"),
    ]  # fmt: skip
    assert alert.jobs[0].url == (
        "https://www.naukri.com/job-listings-full-stack-developer-brightloop-technologies-"
        "bengaluru-0-to-2-years-161226500111"
    )
    assert alert.jobs[1].work_mode == "hybrid"
    assert not alerts.is_apply_confirmation(alert)


def test_naukri_slug_title():
    url = "https://www.naukri.com/jd/job-listings-jr-r-d-engineer-gen-ai-modus-information-systems-noida-1-to-3-years-111226000001?src=x"
    assert alerts.naukri_slug_title(url, ["Modus Information S..."]) == "Jr R D Engineer Gen AI"
    assert alerts.naukri_slug_title(url, ["Somebody Else"]) == ""


def test_job_site_promo_emails_are_skipped_quietly():
    alert = alerts.parse_alert(eml("naukri_safety"))
    assert alert.site is None
    assert alerts.is_promo(alert) and not alerts.looks_like_alert(alert)
    for subject in ("Your profile is popular with recruiters", "Verify your new device"):
        raw = f"From: info@naukri.com\nSubject: {subject}\n\nhello"
        assert not alerts.looks_like_alert(alerts.parse_alert(raw))


def test_apply_confirmations_are_recognized():
    alert = alerts.parse_alert(eml("naukri_applied"))
    assert alerts.is_apply_confirmation(alert)
    assert [(j.title, j.company) for j in alert.jobs] == [
        ("Associate Software Engineer", "Nimbus Cloud Systems")
    ]
    raw = "From: jobs-noreply@linkedin.com\nSubject: Deva, your application was sent to Acme\n\nx"
    assert alerts.is_apply_confirmation(alerts.parse_alert(raw))
    raw = "From: someone@acme.com\nSubject: You applied for 1 job\n\nx"
    assert not alerts.is_apply_confirmation(alerts.parse_alert(raw))


def test_indeed_plain_text_alert():
    alert, jobs = _jobs("indeed")
    assert jobs == [
        ("indeed", "0a1b2c3d4e5f6a7b", "Software Engineer", "Northwind Systems", "Bengaluru, Karnataka"),
        ("indeed", "1111222233334444", "Junior Developer", "Contoso Pvt Ltd", "Remote"),
    ]  # fmt: skip
    assert alert.jobs[1].work_mode == "remote"


def test_forwarded_alert_and_tracked_links():
    alert, jobs = _jobs("forwarded_wellfound")
    assert alert.site == "wellfound"
    assert [j[1:4] for j in jobs] == [
        ("3123456", "Founding Backend Engineer", "Orbitly"),
        ("3999999", "Full Stack Engineer", "Quillio"),
    ]


def test_alert_without_job_links_is_flagged():
    alert = alerts.parse_alert(eml("unreadable_linkedin"))
    assert alert.site is None and alerts.looks_like_alert(alert)


def test_ai_fills_incomplete_cards():
    raw = (
        "From: jobalerts-noreply@linkedin.com\nSubject: Jobs\nContent-Type: text/html\n\n"
        '<a href="https://www.linkedin.com/comm/jobs/view/1234567/">Data Engineer</a>'
    )
    alert = alerts.parse_alert(raw)
    assert not alert.jobs[0].complete

    def ask(system, prompt):
        assert "[JOB 1]" in prompt
        return {"jobs": [{"ref": "JOB 1", "title": "Data Engineer", "company": "Globex"}]}

    assert alerts.fill_with_ai(alert, ask) == 1
    assert alert.jobs[0].company == "Globex"


@pytest.mark.parametrize(
    "url,site,ref",
    [
        ("https://www.instahyre.com/job-298765-backend-engineer-at-orbitly-bangalore/?x=1", "instahyre", "298765"),
        ("https://cutshort.io/job/Backend-Developer-Bengaluru-Orbitly-aB3dE5fG?ref=email", "cutshort", "aB3dE5fG"),
        ("https://www.linkedin.com/jobs/view/senior-engineer-at-acme-3912345678?trk=x", "linkedin", "3912345678"),
        ("https://jobs.lever.co/paytrail/5f1c2a3b", "lever", "paytrail:5f1c2a3b"),
        ("https://www.linkedin.com/comm/jobs/search?keywords=x", None, None),
    ],
)  # fmt: skip
def test_job_links_per_site(url, site, ref):
    hit = alerts.match_job_link(url)
    assert (hit[0], hit[1]) == (site, ref) if site else hit is None


# --- dedupe and polling -------------------------------------------------------------------


def test_same_job_from_alert_and_board_is_one_job(db):
    user = make_user(db)
    company = get_company(db, "Acme Labs Pvt Ltd")
    alert_job = upsert_job(
        db, company,
        Seen(source="alert_email", site="linkedin", source_ref="3912345678",
             url="https://www.linkedin.com/jobs/view/3912345678/", title="Backend Engineer",
             location="Bangalore, Karnataka, India", jd_text="Acme Labs · Bangalore",
             user_id=user.id, partial=True),
    ).job  # fmt: skip
    assert alert_job.partial
    # The board makes it known; the alert's company row gets the board.
    company2 = get_company(db, "Acme Labs", "greenhouse", "acmelabs")
    assert company2.id == company.id
    result = upsert_job(
        db, company2,
        Seen(source="ats", site="greenhouse", source_ref="acmelabs:4012345",
             url="https://boards.greenhouse.io/acmelabs/jobs/4012345", title="Backend Engineer",
             location="Bengaluru, India", jd_text="Build APIs in Python."),
    )  # fmt: skip
    assert result.job.id == alert_job.id and result.new_source and not result.created
    assert not result.job.partial and result.job.jd_text == "Build APIs in Python."
    assert result.job.url.startswith("https://boards.greenhouse.io")
    assert db.scalar(select(JobSource).where(JobSource.site == "linkedin")).job_id == alert_job.id


def test_poll_records_new_changed_and_closed(db):
    user = make_user(db)
    fake = FakeBoards()
    company = get_company(db, "Acme Labs", "greenhouse", "acmelabs")
    db.add(Watch(user_id=user.id, company_id=company.id))
    db.commit()
    with fake.client() as client:
        stats = discovery.poll_company(db, company, client)
        assert stats == {"ok": True, "found": 2, "new": 2, "changed": 0, "closed": 0, "explored": 0}
        assert len(list(db.scalars(select(Match).where(Match.user_id == user.id)))) == 2

        data = board("greenhouse")
        data["jobs"][0]["content"] = "&lt;p&gt;Now with Go.&lt;/p&gt;"
        del data["jobs"][1]
        fake.boards[("greenhouse", "acmelabs")] = data
        stats = discovery.poll_company(db, company, client)
        assert stats["changed"] == 1 and stats["closed"] == 1 and stats["new"] == 0
        closed = db.scalar(select(Job).where(Job.title.startswith("Frontend")))
        assert closed.closed_at is not None
        assert company.open_jobs == 1 and company.poll_ok

        # It comes back: reopened.
        fake.boards[("greenhouse", "acmelabs")] = board("greenhouse")
        discovery.poll_company(db, company, client)
        assert closed.closed_at is None


def test_failing_board_backs_off(db):
    company = get_company(db, "Gone", "lever", "gone")
    fake = FakeBoards()
    with fake.client() as client:
        stats = discovery.poll_company(db, company, client)
    assert not stats["ok"] and company.poll_ok is False and company.fail_count == 1
    assert "wasn't found" in company.poll_message
    wait = company.next_poll_at - now_utc()
    assert timedelta(hours=1) < wait <= timedelta(hours=2)


def test_due_companies_respects_daily_limit(db):
    user = make_user(db)
    a = get_company(db, "A", "lever", "a")
    b = get_company(db, "B", "lever", "b")
    c = get_company(db, "C")  # no board: never polled
    for co in (a, b, c):
        db.add(Watch(user_id=user.id, company_id=co.id))
    a.next_poll_at = now_utc() + timedelta(hours=5)
    db.commit()
    assert [x.name for x in discovery.due_companies(db)] == ["B"]


# --- JD fetch -----------------------------------------------------------------------------

JSONLD_PAGE = """<html><head><script type="application/ld+json">
{"@context": "https://schema.org", "@graph": [{"@type": "Organization", "name": "x"},
 {"@type": "JobPosting", "title": "Platform Engineer", "description": "<p>Run Kubernetes.</p>",
  "hiringOrganization": {"@type": "Organization", "name": "Orbitly"},
  "jobLocationType": "TELECOMMUTE", "datePosted": "2026-12-01"}]}
</script></head><body></body></html>"""


def test_jd_from_public_page_and_robots(db):
    fake = FakeBoards()
    fake.pages["https://wellfound.com/jobs/3123456-founding-backend-engineer"] = (200, JSONLD_PAGE)
    company = get_company(db, "Orbitly")
    job = upsert_job(
        db, company,
        Seen(source="alert_email", site="wellfound", source_ref="3123456",
             url="https://wellfound.com/jobs/3123456-founding-backend-engineer",
             title="Founding Backend Engineer", jd_text="Orbitly · Remote", partial=True),
    ).job  # fmt: skip
    with fake.client() as client:
        assert jd.fill_jd(db, job, client, jd.Robots(client))
    assert job.jd_text == "Run Kubernetes." and not job.partial

    # robots.txt that disallows everything: the page isn't fetched.
    fake.pages["https://wellfound.com/robots.txt"] = (200, "User-agent: *\nDisallow: /")
    with fake.client() as client:
        assert jd.read_page(
            "https://wellfound.com/jobs/3123456-founding-backend-engineer", client, jd.Robots(client)
        ) is None  # fmt: skip


def test_linkedin_pages_are_never_fetched():
    fake = FakeBoards()
    with fake.client() as client:
        assert (
            jd.read_page("https://www.linkedin.com/jobs/view/1/", client, jd.Robots(client)) is None
        )
    assert fake.calls == []


# --- reading the inbox --------------------------------------------------------------------


class FakeIMAP:
    messages: dict[int, bytes] = {}
    validity = 7

    def __init__(self, host, port, timeout=None):
        self.selected = None

    def login(self, user, password):
        assert password == "app-pass"

    def select(self, box, readonly=False):
        assert readonly  # never changes the inbox
        return "OK", [str(len(self.messages)).encode()]

    def response(self, code):
        return code, [str(self.validity).encode()]

    def uid(self, command, *args):
        if command == "SEARCH":
            crit = args[-1]
            if crit.startswith("UID"):
                low = int(crit.split()[1].split(":")[0])
                uids = [u for u in self.messages if u >= low] or [max(self.messages)]
            else:
                uids = list(self.messages)
            return "OK", [" ".join(map(str, uids)).encode()]
        if command == "FETCH":
            assert args[1] == "(BODY.PEEK[])"  # PEEK keeps messages unread
            return "OK", [(b"1 (BODY[] {n}", self.messages[int(args[0])]), b")"]
        raise AssertionError(command)

    def logout(self):
        pass


def _imap_user(db, settings) -> User:
    user = make_user(db)
    db.add(
        Credential(
            user_id=user.id, kind="imap",
            settings={"host": "imap.example.com", "port": 993, "username": "deva.jobs@example.com"},
            secret_encrypted=encrypt_secret("app-pass", settings),
        )
    )  # fmt: skip
    db.commit()
    return user


def test_read_inbox_saves_alert_jobs_and_resumes(db, settings, monkeypatch):
    monkeypatch.setattr(discovery.imaplib, "IMAP4_SSL", FakeIMAP)
    FakeIMAP.messages = {3: eml("linkedin"), 4: eml("naukri"), 5: b"Subject: hi\n\nhello"}
    user = _imap_user(db, settings)
    stats = discovery.read_inbox(db, user, settings, discovery.Budget(60), use_ai=False)
    assert stats == {"emails": 3, "alerts": 2, "jobs": 4, "unparsed": 0, "tracked": 0}
    cursor = db.get(MailCursor, user.id)
    assert cursor.last_uid == 5 and cursor.last_ok and cursor.uidvalidity == 7
    titles = {m.job_id for m in db.scalars(select(Match).where(Match.via == "alert_email"))}
    assert len(titles) == 4

    # Next run: only newer messages are read.
    FakeIMAP.messages[6] = eml("unreadable_linkedin")
    stats = discovery.read_inbox(db, user, settings, discovery.Budget(60), use_ai=False)
    assert stats == {"emails": 1, "alerts": 0, "jobs": 0, "unparsed": 1, "tracked": 0}
    assert cursor.unparsed[0]["subject"] == "New jobs similar to Backend Engineer"


def test_read_inbox_naukri_alerts_promos_and_applies(db, settings, monkeypatch):
    monkeypatch.setattr(discovery.imaplib, "IMAP4_SSL", FakeIMAP)
    FakeIMAP.messages = {
        1: eml("naukri_top_openings"),
        2: eml("naukri_safety"),
        3: eml("naukri_applied"),
    }
    user = _imap_user(db, settings)
    stats = discovery.read_inbox(db, user, settings, discovery.Budget(60), use_ai=False)
    assert stats == {"emails": 3, "alerts": 1, "jobs": 3, "unparsed": 0, "tracked": 1}
    cursor = db.get(MailCursor, user.id)
    assert cursor.unparsed == [] and cursor.parser_version == discovery.PARSER_VERSION
    # The job applied to is tracked as Applied, not shown as a new job in the inbox.
    app = db.scalar(select(Application))
    job = db.get(Job, app.job_id)
    assert (job.title, app.state) == ("Associate Software Engineer", "applied")
    assert app.applied_at.date().isoformat() == "2026-12-16"
    match = db.scalar(select(Match).where(Match.job_id == job.id))
    assert match.status == "saved"


def test_new_parsers_reread_emails_left_unread(db, settings, monkeypatch):
    monkeypatch.setattr(discovery.imaplib, "IMAP4_SSL", FakeIMAP)
    FakeIMAP.messages = {1: eml("naukri_top_openings"), 2: eml("naukri_safety")}
    user = _imap_user(db, settings)
    stale = [{"subject": "How to make your job search safer", "from": "info@naukri.com"}]
    db.add(MailCursor(user_id=user.id, uidvalidity=7, last_uid=2, unparsed=stale))
    db.commit()
    stats = discovery.read_inbox(db, user, settings, discovery.Budget(60), use_ai=False)
    assert stats["emails"] == 2 and stats["jobs"] == 3
    cursor = db.get(MailCursor, user.id)
    assert cursor.unparsed == [] and cursor.parser_version == discovery.PARSER_VERSION
    # Only once.
    stats = discovery.read_inbox(db, user, settings, discovery.Budget(60), use_ai=False)
    assert stats["emails"] == 0


# --- API ----------------------------------------------------------------------------------


def test_watch_list_flow(authed, boards):
    r = authed.post("/api/discovery/companies", json={"careers_url": "jobs.lever.co/paytrail"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["company"]["ats"] == "lever" and body["company"]["open_jobs"] == 1
    assert body["new_jobs"] == 1 and "Lever board" in body["message"]

    # By name: the board is found by probing.
    r = authed.post("/api/discovery/companies", json={"name": "Acme Labs"})
    assert r.json()["company"]["board_token"] == "acmelabs"
    # A careers page that embeds a board.
    boards.pages["https://zentro.example/careers"] = (
        200, '<a href="https://jobs.ashbyhq.com/zentro">Open roles</a>'
    )  # fmt: skip
    r = authed.post(
        "/api/discovery/companies", json={"careers_url": "https://zentro.example/careers"}
    )
    assert r.json()["company"]["ats"] == "ashby"
    # No board anywhere: saved, but marked as not checkable.
    r = authed.post("/api/discovery/companies", json={"name": "Tiny Startup"})
    assert r.status_code == 201 and r.json()["company"]["ats"] is None
    assert "no supported job board" in r.json()["message"]

    companies = authed.get("/api/discovery/companies").json()
    assert [c["name"] for c in companies] == ["Acme Labs", "Paytrail", "Tiny Startup", "Zentro"]

    jobs = authed.get("/api/discovery/jobs").json()
    assert jobs["total"] == 4
    assert {s["label"] for j in jobs["items"] for s in j["sources"]} == {
        "Greenhouse", "Lever", "Ashby"
    }  # fmt: skip

    # Checking again right away is refused (at most hourly by hand, daily on schedule).
    paytrail = next(c for c in companies if c["name"] == "Paytrail")
    assert authed.post(f"/api/discovery/companies/{paytrail['id']}/check").status_code == 429

    # Removing a company takes its untouched jobs out of the inbox.
    assert authed.delete(f"/api/discovery/companies/{paytrail['id']}").status_code == 204
    assert authed.get("/api/discovery/jobs").json()["total"] == 3

    status = authed.get("/api/discovery/status").json()
    health = {a["ats"]: a for a in status["adapters"]}
    assert health["greenhouse"]["companies"] == 1 and health["lever"]["companies"] == 0
    assert status["inbox"]["configured"] is False


def test_jobs_filters_and_status(authed, boards):
    authed.post("/api/discovery/companies", json={"careers_url": "boards.greenhouse.io/acmelabs"})
    authed.put(
        "/api/preferences",
        json={"roles": [{"title": "Backend Engineer", "synonyms": ["SDE"]}]},
    )
    page = authed.get("/api/discovery/jobs", params={"roles_only": True}).json()
    assert [j["title"] for j in page["items"]] == ["Backend Engineer"]
    job_id = page["items"][0]["id"]

    detail = authed.get(f"/api/discovery/jobs/{job_id}").json()
    assert "FastAPI" in detail["jd_text"] and detail["status"] == "shown"

    authed.patch(f"/api/discovery/jobs/{job_id}", json={"status": "dismissed"})
    assert authed.get("/api/discovery/jobs").json()["total"] == 1
    assert authed.get("/api/discovery/jobs", params={"view": "dismissed"}).json()["total"] == 1
    assert authed.get("/api/discovery/jobs", params={"q": "frontend"}).json()["total"] == 1


def test_bulk_status(client, boards):
    from tests.conftest import register

    register(client, "a@example.com")
    client.post("/api/discovery/companies", json={"careers_url": "boards.greenhouse.io/acmelabs"})
    items = client.get("/api/discovery/jobs").json()["items"]
    ids = [j["id"] for j in items]
    assert len(ids) == 2 and all(j["status"] == "new" for j in items)
    client.patch(f"/api/discovery/jobs/{ids[0]}", json={"status": "saved"})

    # Mark read touches only unread jobs, so the saved one stays saved.
    r = client.post(
        "/api/discovery/jobs/bulk", json={"job_ids": ids, "status": "shown", "only_new": True}
    )
    assert r.status_code == 200 and r.json() == {"updated": 1}
    statuses = {j["id"]: j["status"] for j in client.get("/api/discovery/jobs").json()["items"]}
    assert statuses == {ids[0]: "saved", ids[1]: "shown"}

    r = client.post("/api/discovery/jobs/bulk", json={"job_ids": ids, "status": "dismissed"})
    assert r.json() == {"updated": 2}
    assert client.get("/api/discovery/jobs").json()["total"] == 0

    # Another user's jobs are out of reach.
    client.post("/api/auth/logout")
    register(client, "b@example.com")
    r = client.post("/api/discovery/jobs/bulk", json={"job_ids": ids, "status": "saved"})
    assert r.json() == {"updated": 0}
    assert (
        client.post("/api/discovery/jobs/bulk", json={"job_ids": [], "status": "saved"}).status_code
        == 422
    )


def test_jobs_are_private_to_each_user(client, boards):
    from tests.conftest import register

    register(client, "a@example.com")
    client.post("/api/discovery/companies", json={"careers_url": "jobs.lever.co/paytrail"})
    job_id = client.get("/api/discovery/jobs").json()["items"][0]["id"]
    client.post("/api/auth/logout")
    register(client, "b@example.com")
    assert client.get("/api/discovery/jobs").json()["total"] == 0
    assert client.get(f"/api/discovery/jobs/{job_id}").status_code == 404


def test_manual_add_by_link_and_by_paste(authed, boards, monkeypatch):
    r = authed.post(
        "/api/discovery/jobs", json={"url": "https://boards.greenhouse.io/acmelabs/jobs/4012345"}
    )
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["title"] == "Backend Engineer" and job["company"] == "Acme Labs"
    assert job["status"] == "saved" and not job["partial"] and "FastAPI" in job["jd_text"]

    # LinkedIn links aren't read: the description is needed.
    r = authed.post("/api/discovery/jobs", json={"url": "https://www.linkedin.com/jobs/view/1/"})
    assert r.status_code == 422 and "can't be read" in r.json()["detail"]

    # A pasted description with title and company typed in.
    r = authed.post(
        "/api/discovery/jobs",
        json={"jd_text": "We need a Go dev.", "title": "Go Developer", "company": "Initech"},
    )
    assert r.status_code == 201 and r.json()["sources"][0]["label"] == "Added by you"

    # Without them and without an AI model, it asks for them.
    r = authed.post("/api/discovery/jobs", json={"jd_text": "We need a Go dev."})
    assert r.status_code == 422

    # With an AI model, it reads them from the text.
    from app import llm

    monkeypatch.setattr(llm, "config_for", lambda *a: llm.LLMConfig("https://x", "m", "k"))
    monkeypatch.setattr(
        llm, "chat_json",
        lambda *a, **k: {"title": "Rust Engineer", "company": "Hooli", "location": "Pune",
                         "work_mode": "hybrid"},
    )  # fmt: skip
    r = authed.post("/api/discovery/jobs", json={"jd_text": "Rust at Hooli, Pune, hybrid."})
    assert r.status_code == 201
    assert (r.json()["title"], r.json()["company"], r.json()["work_mode"]) == (
        "Rust Engineer", "Hooli", "hybrid"
    )  # fmt: skip


def test_suggestions_from_alert_companies(client, db_session_factory, boards, settings):
    from tests.conftest import register

    me = register(client)
    with db_session_factory() as db:
        user = db.get(User, me["id"])
        alert = alerts.parse_alert(eml("linkedin"))
        discovery.save_alert(db, user, alert)
        db.commit()
        with boards.client() as http:
            # "Paytrail Technologies Pvt Ltd" is found as Paytrail's Lever board too.
            assert discovery.probe_companies(db, http, discovery.Budget(30), 10) == 2
        acme = db.scalar(select(Company).where(Company.normalized_name == "acme labs"))
        assert (acme.ats, acme.board_token) == ("greenhouse", "acmelabs")

    sugg = client.get("/api/discovery/suggestions").json()
    assert [(s["company"]["name"], s["alert_jobs"]) for s in sugg] == [
        ("Acme Labs", 1), ("Paytrail Technologies Pvt Ltd", 1)
    ]  # fmt: skip
    cid = sugg[0]["company"]["id"]
    r = client.post(f"/api/discovery/suggestions/{cid}/watch")
    assert r.status_code == 201 and r.json()["company"]["open_jobs"] == 2
    assert len(client.get("/api/discovery/suggestions").json()) == 1
    # The alert's job and the board's posting were merged.
    jobs = client.get("/api/discovery/jobs").json()
    backend = next(j for j in jobs["items"] if j["title"] == "Backend Engineer")
    assert {s["site"] for s in backend["sources"]} == {"linkedin", "greenhouse"}
    assert jobs["total"] == 3  # Backend (merged), Frontend, and the Paytrail alert job


def test_dismissed_suggestion_stays_hidden(client, db_session_factory, boards):
    from tests.conftest import register

    me = register(client)
    with db_session_factory() as db:
        user = db.get(User, me["id"])
        discovery.save_alert(db, user, alerts.parse_alert(eml("linkedin")))
        acme = db.scalar(select(Company).where(Company.normalized_name == "acme labs"))
        acme.ats, acme.board_token = "greenhouse", "acmelabs"
        db.commit()
    cid = client.get("/api/discovery/suggestions").json()[0]["company"]["id"]
    assert client.post(f"/api/discovery/suggestions/{cid}/dismiss").status_code == 204
    assert client.get("/api/discovery/suggestions").json() == []


def test_run_now_and_tick(authed, boards, monkeypatch, settings, db_session_factory):
    import time

    real_monotonic = time.monotonic
    discovery_router._last_run.clear()  # user ids repeat across tests
    # The first run works even right after the machine boots (monotonic clock near 0).
    monkeypatch.setattr(time, "monotonic", lambda: 5.0)
    authed.post("/api/discovery/companies", json={"careers_url": "jobs.lever.co/paytrail"})
    r = authed.post("/api/discovery/run")
    assert r.status_code == 200 and r.json()["new_jobs"] == 0
    assert authed.post("/api/discovery/run").status_code == 429
    discovery_router._last_run.clear()
    monkeypatch.setattr(time, "monotonic", real_monotonic)

    import app.db

    monkeypatch.setattr(app.db, "SessionLocal", db_session_factory)
    monkeypatch.setattr(discovery, "get_settings", lambda: settings)
    with db_session_factory() as db:
        for company in db.scalars(select(Company)):
            company.next_poll_at = None  # due again
        db.commit()
    settings.cron_secret = "s3cret"
    r = authed.post("/api/jobs/tick", headers={"X-EE-Cron-Secret": "s3cret"})
    assert r.status_code == 200, r.text
    assert r.json()["companies_polled"] == 1 and r.json()["errors"] == []
