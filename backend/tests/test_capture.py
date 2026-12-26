"""Saving the open job page from the browser extension (DISC-11)."""

import pytest
from sqlalchemy import select

from app.discovery import capture
from app.discovery.store import Seen, ensure_match, get_company, now_utc, upsert_job
from app.models import Job, JobSource, Match, User

JD = "We build payment APIs in Python and FastAPI on PostgreSQL and AWS. " * 8
PAGE = {"title": "Backend Engineer", "company": "Acme Labs", "location": "Bengaluru"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """The page's text comes from the extension: saving it must not request the page."""
    import httpx

    def refuse(*a, **k):
        raise AssertionError("saving a page made a request")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)


def save(client, url, **over):
    return client.post("/api/discovery/jobs/page", json={"url": url, "jd_text": JD, **PAGE, **over})


def from_alert(factory, ref="4012345678", company="Acme Labs", source="alert_email", **over):
    with factory() as db:
        user = db.scalar(select(User))
        seen = {
            "source": source, "site": "linkedin", "source_ref": ref, "title": "Backend Engineer",
            "url": f"https://www.linkedin.com/jobs/view/{ref}/", "location": "Bengaluru",
            "jd_text": "Acme Labs · Bengaluru", "partial": True, "user_id": user.id, **over,
        }  # fmt: skip
        job = upsert_job(db, get_company(db, company), Seen(**seen)).job
        ensure_match(db, user.id, job.id, "alert_email")
        db.commit()
        return job.id


@pytest.mark.parametrize(
    "url,site,ref",
    [
        ("https://www.linkedin.com/jobs/view/4012345678/?trk=x", "linkedin", "4012345678"),
        ("https://in.linkedin.com/jobs/view/sde-at-acme-4012345678", "linkedin", "4012345678"),
        ("https://www.linkedin.com/jobs/search/?currentJobId=4012345678&k=a", "linkedin",
         "4012345678"),
        ("https://www.naukri.com/job-listings-sde-acme-pune-0-to-2-years-161226001234?src=x",
         "naukri", "161226001234"),
        ("https://in.indeed.com/jobs?q=sde&vjk=0123456789abcdef", "indeed", "0123456789abcdef"),
        ("https://boards.greenhouse.io/acmelabs/jobs/4012345", "greenhouse", "acmelabs:4012345"),
        ("https://www.acme.com/jobs/7?utm_source=li&team=a", "acme.com",
         "https://www.acme.com/jobs/7?team=a"),
    ],
)  # fmt: skip
def test_identify(url, site, ref):
    assert capture.identify(url)[:2] == (site, ref)


def test_new_page_is_saved_and_scored(authed, db_session_factory):
    r = save(authed, "https://www.naukri.com/job-listings-x-acme-pune-0-to-2-years-161226001234")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["created"] and not out["description_added"] and not out["partial"]
    assert out["status"] == "saved" and out["score"] is not None
    assert out["sources"][0]["label"] == "Naukri"
    again = save(authed, out["url"]).json()
    assert again["id"] == out["id"] and not again["created"] and not again["description_added"]


def test_alert_job_gains_its_description(authed, db_session_factory):
    authed.put(
        "/api/preferences",
        json={
            "roles": [{"title": "Backend Engineer", "synonyms": []}],
            "stacks": ["Python", "FastAPI", "PostgreSQL", "AWS"],
            "locations": ["Bengaluru"],
        },
    )
    job_id = from_alert(db_session_factory)
    # The page names the company differently, and was opened from a search page.
    r = save(
        authed,
        "https://www.linkedin.com/jobs/search/?currentJobId=4012345678",
        company="Acme Laboratories",
    )
    out = r.json()
    assert out["id"] == job_id and out["description_added"] and not out["created"]
    assert out["company"] == "Acme Labs" and not out["partial"] and out["status"] == "saved"
    # Not a snippet any more, but unread until the AI gets to it.
    assert out["score_source"] == "keywords" and not out["checked"]
    with db_session_factory() as db:
        assert len(list(db.scalars(select(Job)))) == 1
        assert len(list(db.scalars(select(JobSource)))) == 1


def test_same_job_from_another_site_is_not_doubled(authed, db_session_factory):
    job_id = from_alert(db_session_factory)
    out = save(authed, "https://acme.com/careers/backend").json()
    assert out["id"] == job_id and out["description_added"]


def test_dismissed_job_comes_back_and_closed_one_reopens(authed, db_session_factory):
    job_id = from_alert(db_session_factory)
    with db_session_factory() as db:
        db.scalar(select(Match)).status = "dismissed"
        db.get(Job, job_id).closed_at = now_utc()
        db.commit()
    out = save(authed, "https://www.linkedin.com/jobs/view/4012345678/").json()
    assert out["status"] == "saved" and out["closed_at"] is None and out["score"] is not None


def test_company_board_copy_is_kept(authed, db_session_factory):
    board = "The board's own description. " * 10
    from_alert(db_session_factory, source="ats", site="greenhouse", ref="acmelabs:1",
               jd_text=board, partial=False)  # fmt: skip
    out = save(authed, "https://www.linkedin.com/jobs/view/4012345678/").json()
    assert not out["created"] and not out["description_added"]
    assert authed.get(f"/api/discovery/jobs/{out['id']}").json()["jd_text"] == board


def test_two_jobs_at_one_address_stay_apart(authed):
    url = "https://careers.acme.com/openings"
    a = save(authed, url).json()
    b = save(authed, url, title="Data Analyst").json()
    assert a["id"] != b["id"] and b["created"]
    assert save(authed, url, title="Data Analyst").json()["id"] == b["id"]
    assert save(authed, url).json()["id"] == a["id"]


def test_page_without_a_description_stays_partial(authed, db_session_factory):
    out = save(authed, "https://acme.com/jobs/1", jd_text="Apply now").json()
    assert out["partial"]
    assert save(authed, "https://acme.com/jobs/1").json()["description_added"]


def test_needs_sign_in_title_and_web_address(client):
    assert save(client, "https://acme.com/jobs/1").status_code == 401
    from tests.conftest import register

    register(client)
    assert save(client, "https://acme.com/jobs/1", title=" ").status_code == 422
    assert save(client, "chrome://extensions").status_code == 422
