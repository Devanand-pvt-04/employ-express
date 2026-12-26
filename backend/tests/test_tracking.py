"""Milestone 6: application tracking, emails about applications, review queue, ghosting,
follow-ups, instant alerts and the digest's applications section."""

from datetime import timedelta
from email.message import EmailMessage
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app import notify
from app.discovery import run as discovery
from app.discovery.store import Seen, get_company, now_utc, upsert_job
from app.matching import digest
from app.models import (
    Application,
    ApplicationEvent,
    Company,
    Credential,
    Document,
    Job,
    Match,
    Preference,
    User,
)
from app.security import encrypt_secret
from app.tracking import inbox, states
from app.tracking import run as tracking
from app.tracking.classify import Email, Target, by_rules, classify, link
from tests.test_discovery import FakeIMAP, eml
from tests.test_matching import make_job, make_user


@pytest.fixture
def db(db_session_factory):
    with db_session_factory() as session:
        yield session


def mail(subject="", text="", sender="jobs@acme.com", name="Acme Labs") -> Email:
    return Email(msg_id="<1@x>", sender=sender, sender_name=name, subject=subject, text=text)


def raw_email(subject, body, sender="Priya at Acme Labs <priya@acmelabs.com>", msg_id="<m1@x>"):
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "deva.jobs@example.com"
    msg["Subject"] = subject
    msg["Message-ID"] = msg_id
    msg["Date"] = "Wed, 16 Dec 2026 10:00:00 +0530"
    msg.set_content(body)
    return msg.as_bytes()


def track(db, user, job, state="applied", **kw) -> Application:
    app = Application(
        user_id=user.id, job_id=job.id, state="saved", last_event_at=now_utc(), notes="",
        contacts=[], interviews=[], **kw,
    )  # fmt: skip
    db.add(app)
    db.flush()
    states.move(db, app, state, pref=db.get(Preference, user.id))
    db.commit()
    return app


# --- classifying (TRK-2) ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "subject,text,kind",
    [
        ("Thank you for applying to Acme Labs", "We have received your application.", "received"),
        (
            "Your application to Acme Labs",
            "Thank you for applying. Unfortunately, we have decided to move forward with other "
            "candidates.",
            "rejection",
        ),
        ("Interview invitation", "We'd like to invite you to a technical interview.", "interview"),
        ("Next steps", "Please share your availability for a call next week.", "interview"),
        ("Coding round", "Please complete the online assessment on HackerRank.", "assessment"),
        ("Offer letter", "We are pleased to extend an offer to you.", "offer"),
        ("Team lunch", "Pizza on Friday", "other"),
        # Mentioning the interview process isn't an invite.
        ("Thanks for applying", "Our interview process has three rounds.", "received"),
    ],
)
def test_rules_classify_common_emails(subject, text, kind):
    assert by_rules(mail(subject, text))[0] == kind


def test_two_kinds_at_once_are_unsure():
    kind, conf = by_rules(mail("Interview update", "Unfortunately we need to reschedule your "
                                "interview. Please share your availability."))  # fmt: skip
    assert kind == "rejection" and conf < 0.85


def test_link_by_domain_display_name_and_title():
    apps = [
        Target(1, "Acme Labs Pvt Ltd", "Backend Engineer", "applied"),
        Target(2, "Globex", "Backend Engineer", "applied"),
        Target(3, "Globex", "Data Analyst", "applied"),
    ]
    assert link(mail("Update", "", sender="hr@acmelabs.com", name="HR"), apps)[:2] == (1, True)
    # Applicant systems send for the company: the name is in the display name or subject.
    m = mail("Your application to Globex: Data Analyst", "", "no-reply@greenhouse.io", "Globex")
    assert link(m, apps)[:2] == (3, True)
    unclear = mail("Your application", "Thanks", "no-reply@greenhouse.io", "Globex Hiring")
    app_id, sure, cands = link(unclear, apps)
    assert app_id is None and not sure and set(cands) == {2, 3}
    assert link(mail("Hi", "", "a@other.com", "Someone"), apps) == (None, False, [])


def test_ai_reads_what_rules_cannot():
    apps = [Target(1, "Acme Labs", "Backend Engineer", "applied")]
    asked = []

    def ask(system, prompt):
        asked.append(prompt)
        return {"kind": "interview", "confidence": 0.92, "application_id": 1}

    m = mail("Acme Labs: next steps for your application", "Are you free Tuesday at 3?")
    v = classify(m, apps, ask)
    assert (v.kind, v.by, v.application_id, v.linked_sure) == ("interview", "ai", 1, True)
    # Mail that isn't about hiring never costs an AI call.
    classify(mail("Newsletter", "Our product update", "news@shop.com", "Shop"), apps, ask)
    assert len(asked) == 1


# --- emails from the inbox (TRK-2, TRK-3) ------------------------------------------------------


def test_clear_email_moves_status_on_its_own(db):
    user = make_user(db)
    job, _ = make_job(db, user)
    app = track(db, user, job)
    raw = raw_email("Your application", "Thank you for applying. Unfortunately we will not be "
                    "moving forward.")  # fmt: skip
    assert inbox.handle(db, user, raw) == "moved"
    db.commit()
    assert app.state == "rejected"
    events = db.scalars(select(ApplicationEvent).order_by(ApplicationEvent.id)).all()
    assert [e.kind for e in events] == ["status_change", "email", "status_change"]
    assert events[1].resolution == "auto" and events[2].source == "email"
    assert app.contacts == [{"name": "Priya at Acme Labs", "email": "priya@acmelabs.com",
                             "role": ""}]  # fmt: skip
    # The same email read again is skipped.
    assert inbox.handle(db, user, raw) is None


def test_unsure_or_unplaced_emails_wait_for_review(db):
    user = make_user(db)
    job, _ = make_job(db, user)
    app = track(db, user, job)
    mixed = raw_email("Interview", "Unfortunately we need to reschedule your interview. "
                      "Please share your availability.", msg_id="<a@x>")  # fmt: skip
    assert inbox.handle(db, user, mixed) == "review"
    stranger = raw_email(
        "Thank you for applying", "We received your application.",
        sender="Careers <careers@initech.com>", msg_id="<b@x>",
    )  # fmt: skip
    assert inbox.handle(db, user, stranger) == "review"
    db.commit()
    assert app.state == "applied"
    queued = db.scalars(select(ApplicationEvent).where(ApplicationEvent.needs_review)).all()
    assert [(e.application_id, e.suggested_state) for e in queued] == [
        (app.id, "rejected"),
        (None, "applied"),
    ]


def test_auto_move_can_be_turned_off(db):
    user = make_user(db, auto_move_status=False)
    job, _ = make_job(db, user)
    app = track(db, user, job)
    raw = raw_email("Interview invitation", "We'd like to invite you to an interview.")
    assert inbox.handle(db, user, raw) == "review"
    assert app.state == "applied"


def test_reply_that_changes_nothing_lands_on_the_timeline(db):
    user = make_user(db)
    job, _ = make_job(db, user)
    app = track(db, user, job)
    assert app.follow_up_at is not None
    raw = raw_email("Re: Backend Engineer", "Hi Deva, what's your notice period?")
    assert inbox.handle(db, user, raw) == "reply"
    db.commit()
    assert app.state == "applied" and app.follow_up_at is None
    # A late "received" for something already further along changes nothing either.
    states.move(db, app, "interview")
    late = raw_email("Thanks for applying", "We received your application.", msg_id="<late@x>")
    assert inbox.handle(db, user, late) == "reply"
    assert app.state == "interview"


def test_own_digests_and_unrelated_mail_are_skipped(db):
    user = make_user(db)
    job, _ = make_job(db, user)
    track(db, user, job)
    own = raw_email("EmployExpress: 3 new job matches", "Acme Labs interview", "me@x.com")
    assert inbox.handle(db, user, own) is None
    shop = raw_email("Your order", "Shipped", "orders@shop.com", "<s@x>")
    assert inbox.handle(db, user, shop) is None
    assert db.scalar(select(ApplicationEvent).where(ApplicationEvent.kind == "email")) is None


def test_inbox_read_tracks_application_emails(db, settings, monkeypatch):
    monkeypatch.setattr(discovery.imaplib, "IMAP4_SSL", FakeIMAP)
    user = make_user(db)
    db.add(
        Credential(
            user_id=user.id, kind="imap",
            settings={"host": "imap.example.com", "username": "deva.jobs@example.com"},
            secret_encrypted=encrypt_secret("app-pass", settings),
        )
    )  # fmt: skip
    job, _ = make_job(db, user)
    app = track(db, user, job)
    FakeIMAP.messages = {
        9: raw_email("Interview invitation", "We'd like to invite you to an interview.")
    }
    stats = discovery.read_inbox(db, user, settings, discovery.Budget(60), use_ai=False)
    assert stats["tracked"] == 1 and stats["unparsed"] == 0
    db.refresh(app)
    assert app.state == "interview"


def test_applied_on_site_moves_a_saved_application(db):
    user = make_user(db)
    job, _ = make_job(db, user)
    app = track(db, user, job, state="applying")
    raw = raw_email("You applied for 1 job on 16 Dec", "Backend Engineer at Acme Labs",
                    "Naukri <info@naukri.com>", "<ap1@naukri.com>")  # fmt: skip
    assert inbox.applied_on_site(db, user, raw, [job.id]) == "applied"
    db.refresh(app)
    assert app.state == "applied" and app.applied_at.day == 16
    assert inbox.applied_on_site(db, user, raw, [job.id]) is None  # read once only


def test_applied_on_site_asks_when_auto_moves_are_off_or_jobs_unread(db):
    user = make_user(db)
    pref = db.get(Preference, user.id) or Preference(user_id=user.id)
    pref.auto_move_status = False
    db.add(pref)
    job, _ = make_job(db, user)
    app = track(db, user, job, state="saved")
    raw = raw_email("You applied for 1 job on 16 Dec", "x", "info@naukri.com", "<ap2@x>")
    assert inbox.applied_on_site(db, user, raw, [job.id]) == "review"
    db.refresh(app)
    assert app.state == "saved"
    raw = raw_email("You applied for 2 jobs on 17 Dec", "x", "info@naukri.com", "<ap3@x>")
    assert inbox.applied_on_site(db, user, raw, []) == "review"
    event = db.scalar(select(ApplicationEvent).where(ApplicationEvent.email_msg_id == "<ap3@x>"))
    assert event.needs_review and event.application_id is None


def test_forwarded_email_reads_as_the_original():
    raw = eml("forwarded_workable_applied")
    m = inbox.parse(raw)
    assert (m.sender, m.sender_name, m.subject) == (
        "noreply@candidates.workablemail.com",
        "Workable",
        "Thanks for applying to Weekday AI",
    )
    outlook = raw_email(
        "FW: Interview invitation",
        "-----Original Message-----\nFrom: Priya <priya@acmelabs.com>\nSent: Monday\n"
        "Subject: Interview invitation\n\nWe'd like to invite you to an interview.",
        "deva.personal@example.com",
    )
    assert inbox.parse(outlook).sender == "priya@acmelabs.com"
    assert inbox.parse(raw_email("Hi", "no forward here")).sender == "priya@acmelabs.com"


def _workable_inbox(db, settings, monkeypatch):
    monkeypatch.setattr(discovery.imaplib, "IMAP4_SSL", FakeIMAP)
    user = make_user(db)
    db.add(
        Credential(
            user_id=user.id, kind="imap",
            settings={"host": "imap.example.com", "username": "deva.jobs@example.com"},
            secret_encrypted=encrypt_secret("app-pass", settings),
        )
    )  # fmt: skip
    db.commit()
    FakeIMAP.messages = {1: eml("forwarded_workable_applied")}
    return user


def _read(db, user, settings):
    return discovery.read_inbox(db, user, settings, discovery.Budget(60), use_ai=False)


def test_hiring_system_confirmation_links_by_job_link(db, settings, monkeypatch):
    """Applied through the app to a job from Weekday AI's Workable board; the forwarded
    "Thanks for applying" links that same posting."""
    user = _workable_inbox(db, settings, monkeypatch)
    company = get_company(db, "Weekday", "workable", "weekday-ai")
    job = upsert_job(db, company, Seen(source="ats", site="workable",
                     source_ref="weekday-ai:7A1B2C3D4E", url="https://x",
                     title="Full Stack Developer - Node.js", location="Bengaluru")).job  # fmt: skip
    db.add(Match(user_id=user.id, job_id=job.id, via="watch", status="saved"))
    app = track(db, user, job, state="applying")
    jobs_before = db.scalar(select(func.count()).select_from(Job))
    stats = _read(db, user, settings)
    assert stats["tracked"] == 1 and stats["alerts"] == 0 and stats["unparsed"] == 0
    db.refresh(app)
    assert app.state == "applied"
    assert db.scalar(select(func.count()).select_from(Job)) == jobs_before  # no junk job


def test_hiring_system_confirmation_links_by_company(db, settings, monkeypatch):
    user = _workable_inbox(db, settings, monkeypatch)
    job, _ = make_job(db, user, title="Full Stack Developer - Node.js", company="Weekday AI")
    app = track(db, user, job, state="applying")
    assert _read(db, user, settings)["tracked"] == 1
    db.refresh(app)
    assert app.state == "applied"


def test_hiring_system_confirmation_for_an_untracked_job(db, settings, monkeypatch):
    user = _workable_inbox(db, settings, monkeypatch)
    assert _read(db, user, settings)["tracked"] == 1
    app = db.scalar(select(Application).where(Application.user_id == user.id))
    job = db.get(Job, app.job_id)
    company = db.get(Company, job.company_id)
    assert (job.title, company.name, app.state) == (
        "Full Stack Developer - Node.js",
        "Weekday AI",
        "applied",
    )


# --- the API: tracking, timeline, review queue -------------------------------------------------


def _setup_job(client, db_session_factory):
    me = client.get("/api/auth/me").json()
    with db_session_factory() as db:
        user = db.get(User, me["id"])
        pref = db.get(Preference, user.id) or Preference(user_id=user.id)
        pref.follow_up_after_days = 5
        db.add(pref)
        db.commit()
        job, _ = make_job(db, user)
        doc = Document(
            user_id=user.id, kind="tailored_resume", job_id=job.id, title="v1",
            fact_ids=[], content={},
        )  # fmt: skip
        db.add(doc)
        db.commit()
        return user.id, job.id, doc.id


def test_apply_flow_keeps_the_resume_sent(authed, db_session_factory):
    user_id, job_id, doc_id = _setup_job(authed, db_session_factory)
    r = authed.post("/api/tracker/applications", json={"job_id": job_id})
    assert r.status_code == 200 and r.json()["state"] == "applying"
    app_id = r.json()["id"]
    # The job shows as tracked in the Jobs inbox.
    jobs = authed.get("/api/discovery/jobs").json()["items"]
    assert jobs[0]["application_state"] == "applying"
    r = authed.post(
        "/api/tracker/applications",
        json={"job_id": job_id, "state": "applied", "document_id": doc_id},
    )
    body = r.json()
    assert body["state"] == "applied" and body["document"]["id"] == doc_id
    assert body["document"]["sent_at"] and body["applied_at"] and body["follow_up_at"]
    r = authed.patch(
        f"/api/tracker/applications/{app_id}",
        json={
            "notes": "Referred by Ravi",
            "contacts": [{"name": "Priya", "email": "priya@acme.com", "role": "Recruiter"}],
            "interviews": [{"at": "2026-12-20T15:00:00+05:30", "title": "Tech round"}],
            "state": "interview",
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "interview" and r.json()["follow_up_at"] is None
    detail = authed.get(f"/api/tracker/applications/{app_id}").json()
    assert [e["to_state"] for e in detail["events"]] == ["interview", "applied", "applying"]
    assert detail["documents"][0]["id"] == doc_id
    assert detail["interviews"][0]["title"] == "Tech round"
    # A sent version can't be deleted.
    assert authed.delete(f"/api/tailor/documents/{doc_id}").status_code == 422
    assert authed.get("/api/tracker/board").json()["applications"][0]["id"] == app_id
    assert authed.delete(f"/api/tracker/applications/{app_id}").status_code == 204
    assert authed.get("/api/tracker/board").json()["applications"] == []


def test_board_lists_saved_jobs_not_tracked_yet(authed, db_session_factory):
    _, job_id, _ = _setup_job(authed, db_session_factory)
    authed.patch(f"/api/discovery/jobs/{job_id}", json={"status": "saved"})
    board = authed.get("/api/tracker/board").json()
    assert [j["job_id"] for j in board["saved_jobs"]] == [job_id]
    authed.post("/api/tracker/applications", json={"job_id": job_id})
    assert authed.get("/api/tracker/board").json()["saved_jobs"] == []


def _tracked(client) -> list[tuple[str, int]]:
    board = client.get("/api/tracker/board").json()
    return [(a["state"], a["job_id"]) for a in board["applications"]] + [
        ("job", j["job_id"]) for j in board["saved_jobs"]
    ]


@pytest.mark.parametrize("state", ["saved", "applying"])
@pytest.mark.parametrize("bulk", [False, True])
def test_dismissing_takes_a_job_not_applied_to_off_the_tracker(
    authed, db_session_factory, state, bulk
):
    _, job_id, _ = _setup_job(authed, db_session_factory)

    def set_status(status):
        if bulk:
            body = {"job_ids": [job_id], "status": status}
            r = authed.post("/api/discovery/jobs/bulk", json=body)
        else:
            r = authed.patch(f"/api/discovery/jobs/{job_id}", json={"status": status})
        assert r.status_code == 200, r.text

    set_status("saved")
    app_id = authed.post("/api/tracker/applications", json={"job_id": job_id}).json()["id"]
    url = f"/api/tracker/applications/{app_id}"
    authed.patch(url, json={"state": state, "notes": "Ask Priya"})
    assert _tracked(authed) == [(state, job_id)]
    assert authed.get("/api/home").json()["counts"]["active_applications"] == 1

    set_status("dismissed")
    assert _tracked(authed) == []
    assert authed.get("/api/home").json()["counts"]["active_applications"] == 0

    # Undo brings it back whole.
    set_status("saved")
    assert _tracked(authed) == [(state, job_id)]
    assert authed.get(url).json()["notes"] == "Ask Priya"


def test_dismissing_keeps_a_job_applied_to(authed, db_session_factory):
    _, job_id, _ = _setup_job(authed, db_session_factory)
    app_id = authed.post(
        "/api/tracker/applications", json={"job_id": job_id, "state": "applied"}
    ).json()["id"]
    authed.patch(f"/api/discovery/jobs/{job_id}", json={"status": "dismissed"})
    assert _tracked(authed) == [("applied", job_id)]
    # Moving it back by hand doesn't make it vanish.
    authed.patch(f"/api/tracker/applications/{app_id}", json={"state": "saved"})
    assert _tracked(authed) == [("saved", job_id)]


@pytest.mark.parametrize("state", ["applied", "interview", "rejected", "ghosted"])
def test_a_job_applied_to_leaves_the_jobs_page(authed, db_session_factory, state):
    _, job_id, _ = _setup_job(authed, db_session_factory)

    def listed(view):
        page = authed.get(f"/api/discovery/jobs?view={view}").json()
        assert page["total"] == len(page["items"])
        return job_id in [j["id"] for j in page["items"]]

    authed.patch(f"/api/discovery/jobs/{job_id}", json={"status": "saved"})
    body = {"job_id": job_id, "state": "applying"}
    app = authed.post("/api/tracker/applications", json=body).json()
    assert all(listed(v) for v in ("inbox", "saved", "all"))  # not submitted yet

    url = f"/api/tracker/applications/{app['id']}"
    authed.patch(url, json={"state": state})
    assert not any(listed(v) for v in ("inbox", "saved", "dismissed", "all"))
    assert [a["id"] for a in authed.get("/api/tracker/board").json()["applications"]] == [app["id"]]
    assert authed.get(f"/api/discovery/jobs/{job_id}").status_code == 200  # tracker reads the text

    authed.patch(url, json={"state": "applying"})  # marked by mistake
    assert listed("inbox")


def test_applying_to_a_dismissed_job_puts_it_on_the_tracker(authed, db_session_factory):
    _, job_id, _ = _setup_job(authed, db_session_factory)
    authed.patch(f"/api/discovery/jobs/{job_id}", json={"status": "dismissed"})
    authed.post("/api/tracker/applications", json={"job_id": job_id})
    assert _tracked(authed) == [("applying", job_id)]


def test_a_saved_job_doesnt_return_after_stop_tracking(authed, db_session_factory):
    _, job_id, _ = _setup_job(authed, db_session_factory)
    authed.patch(f"/api/discovery/jobs/{job_id}", json={"status": "saved"})
    app_id = authed.post("/api/tracker/applications", json={"job_id": job_id}).json()["id"]
    assert authed.delete(f"/api/tracker/applications/{app_id}").status_code == 204
    assert _tracked(authed) == []


def test_other_users_cant_touch_an_application(authed, client, db_session_factory):
    _, job_id, _ = _setup_job(authed, db_session_factory)
    app_id = authed.post("/api/tracker/applications", json={"job_id": job_id}).json()["id"]
    authed.post("/api/auth/logout")
    client.post("/api/auth/register", json={"email": "friend@example.com", "password": "x" * 10})
    assert client.get(f"/api/tracker/applications/{app_id}").status_code == 404
    assert client.post("/api/tracker/applications", json={"job_id": job_id}).status_code == 404


def test_review_queue_accept_and_ignore(authed, db_session_factory):
    user_id, job_id, _ = _setup_job(authed, db_session_factory)
    app_id = authed.post(
        "/api/tracker/applications", json={"job_id": job_id, "state": "applied"}
    ).json()["id"]
    with db_session_factory() as db:
        user = db.get(User, user_id)
        unplaced = raw_email("Interview invitation", "We'd like to invite you to an interview.",
                             sender="Talent <talent@greenhouse.io>", msg_id="<r1@x>")  # fmt: skip
        assert inbox.handle(db, user, unplaced) == "review"
        other = raw_email("Thanks for applying", "We received your application.",
                          sender="hr@initech.com", msg_id="<r2@x>")  # fmt: skip
        assert inbox.handle(db, user, other) == "review"
        db.commit()
    queue = authed.get("/api/tracker/review").json()
    assert len(queue) == 2
    assert authed.get("/api/tracker/summary").json()["review"] == 2
    first = next(q for q in queue if q["classification"] == "interview")
    assert first["application"] is None and first["candidates"] == []
    r = authed.post(f"/api/tracker/review/{first['id']}", json={"action": "accept"})
    assert r.status_code == 422  # needs an application picked
    r = authed.post(
        f"/api/tracker/review/{first['id']}",
        json={"action": "accept", "application_id": app_id},
    )
    assert r.status_code == 200 and r.json()["resolution"] == "accepted"
    assert authed.get(f"/api/tracker/applications/{app_id}").json()["state"] == "interview"
    second = next(q for q in queue if q["classification"] == "received")
    authed.post(f"/api/tracker/review/{second['id']}", json={"action": "ignore"})
    assert authed.get("/api/tracker/review").json() == []


# --- ghosting, undo, alerts, digest -------------------------------------------------------------


def test_ghosting_and_undo(authed, db_session_factory):
    user_id, job_id, _ = _setup_job(authed, db_session_factory)
    app_id = authed.post(
        "/api/tracker/applications", json={"job_id": job_id, "state": "applied"}
    ).json()["id"]
    with db_session_factory() as db:
        app = db.get(Application, app_id)
        app.last_event_at = now_utc() - timedelta(days=22)
        db.commit()
        assert tracking.ghost(db) == 1
        assert tracking.ghost(db) == 0
    detail = authed.get(f"/api/tracker/applications/{app_id}").json()
    assert detail["state"] == "ghosted"
    ghost_event = detail["events"][0]
    assert ghost_event["source"] == "auto" and ghost_event["can_undo"]
    r = authed.post(f"/api/tracker/events/{ghost_event['id']}/undo")
    assert r.status_code == 200 and r.json()["state"] == "applied"
    assert authed.post(f"/api/tracker/events/{ghost_event['id']}/undo").status_code == 422


def test_a_reply_revives_a_ghosted_application(db):
    user = make_user(db)
    job, _ = make_job(db, user)
    app = track(db, user, job, state="ghosted")
    assert inbox.handle(db, user, raw_email("Re: your application", "Are you still keen?")) == (
        "moved"
    )
    assert app.state == "applied"


def test_instant_alert_for_interviews_and_offers(db, settings, monkeypatch):
    user = make_user(db)
    job, _ = make_job(db, user)
    track(db, user, job)
    inbox.handle(db, user, raw_email("Interview invitation", "We'd like to invite you to an "
                                     "interview."))  # fmt: skip
    db.commit()
    sent = []
    monkeypatch.setattr(
        notify, "send_telegram",
        lambda db, uid, text, settings: sent.append(text) or notify.Sent("telegram", True, "ok"),
    )  # fmt: skip
    assert tracking.instant_alerts(db, settings) == {user.id: "ok"}
    assert "Interview invite" in sent[0] and "Backend Engineer at Acme Labs" in sent[0]
    assert tracking.instant_alerts(db, settings) == {}  # once only


def test_instant_alerts_respect_the_switch(db, settings, monkeypatch):
    user = make_user(db, notify_instant=False)
    job, _ = make_job(db, user)
    track(db, user, job)
    inbox.handle(db, user, raw_email("Offer letter", "We are pleased to extend an offer."))
    db.commit()
    monkeypatch.setattr(notify, "send_telegram", lambda *a, **k: pytest.fail("sent"))
    assert tracking.instant_alerts(db, settings) == {}


def test_digest_has_an_applications_section(db, settings):
    user = make_user(db)
    job, _ = make_job(db, user)
    app = track(db, user, job)
    app.follow_up_at = now_utc() - timedelta(hours=1)
    app.interviews = [{"at": (now_utc() + timedelta(days=1)).isoformat(), "title": "HR round"}]
    other_job, _ = make_job(db, user, title="Data Engineer", company="Globex")
    other = track(db, user, other_job)
    db.commit()
    other.last_event_at = now_utc() - timedelta(days=30)
    db.commit()
    tracking.ghost(db)
    pref = db.get(Preference, user.id)
    d = digest.build(db, user, pref, settings)
    assert "Your applications" in d.text
    assert "Data Engineer at Globex: Applied → Ghosted (no reply)" in d.text
    assert "Time to follow up" in d.text and "HR round" in d.text
    assert "Your applications" in d.telegram and "Your applications" in d.html
    tracking.mark_reminded(db, user, d.applications)
    db.commit()
    again = tracking.section(db, user, now_utc(), ZoneInfo("Asia/Kolkata"))
    assert again.follow_ups == []  # reminded once
    events = select(ApplicationEvent).where(ApplicationEvent.application_id == app.id)
    kinds = [e.kind for e in db.scalars(events)]
    assert "reminder" in kinds


def test_digest_leaves_out_jobs_applied_to(db, settings):
    user = make_user(db)
    pref = db.get(Preference, user.id)
    job, match = make_job(db, user)
    match.score, match.checked = 90, True
    app = track(db, user, job, state="applying")
    assert digest.build(db, user, pref, settings).match_ids == [match.id]
    states.move(db, app, "applied", pref=pref)
    db.commit()
    assert digest.build(db, user, pref, settings).match_ids == []


def test_states_only_move_forward_on_their_own():
    assert states.advances("applied", "interview")
    assert not states.advances("interview", "applied")
    assert states.advances("interview", "rejected")
    assert not states.advances("offer", "rejected")
    assert not states.advances("withdrawn", "interview")
    assert states.advances("ghosted", "screening")
