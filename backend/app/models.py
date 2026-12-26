from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120), default="")
    password_hash: Mapped[str] = mapped_column(String(100))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    preference: Mapped["Preference"] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )


class Preference(Base):
    """Every search setting for one user. Nothing here is hardcoded in code (PREF-4)."""

    __tablename__ = "preferences"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # [{"title": "Backend Engineer", "synonyms": ["Backend Developer", "SDE"]}]
    roles: Mapped[list] = mapped_column(JSON, default=list)
    stacks: Mapped[list] = mapped_column(JSON, default=list)
    exp_min: Mapped[float | None] = mapped_column(default=None)
    exp_max: Mapped[float | None] = mapped_column(default=None)
    locations: Mapped[list] = mapped_column(JSON, default=list)
    work_modes: Mapped[list] = mapped_column(JSON, default=list)  # remote / hybrid / onsite
    notice_period_days: Mapped[int | None] = mapped_column(Integer, default=None)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    current_ctc: Mapped[float | None] = mapped_column(default=None)
    expected_ctc: Mapped[float | None] = mapped_column(default=None)
    include_keywords: Mapped[list] = mapped_column(JSON, default=list)
    exclude_keywords: Mapped[list] = mapped_column(JSON, default=list)
    excluded_companies: Mapped[list] = mapped_column(JSON, default=list)
    score_threshold: Mapped[int] = mapped_column(Integer, default=60)
    digest_size: Mapped[int] = mapped_column(Integer, default=15)
    digest_time: Mapped[str] = mapped_column(String(5), default="08:00")  # HH:MM, user's timezone
    notify_email: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_telegram: Mapped[bool] = mapped_column(Boolean, default=True)
    ghosted_after_days: Mapped[int] = mapped_column(Integer, default=21)
    # Application tracking (Milestone 6). Days after applying to suggest a follow-up; 0 is off.
    follow_up_after_days: Mapped[int] = mapped_column(Integer, default=7)
    # Move an application's status on its own when an email is classified with high
    # confidence (TRK-3); otherwise every suggestion waits in the review queue.
    auto_move_status: Mapped[bool] = mapped_column(Boolean, default=True)
    # An instant Telegram message for interview invites and offers (NOT-3).
    notify_instant: Mapped[bool] = mapped_column(Boolean, default=True)
    # An instant Telegram message for each new match at or above alert_threshold (NOT-5).
    notify_matches: Mapped[bool] = mapped_column(Boolean, default=True)
    alert_threshold: Mapped[int] = mapped_column(Integer, default=80)
    # Proactive discovery: jobs the app goes looking for, beyond the watch list and alerts.
    # Search job sites (Adzuna, Jooble, Himalayas) for the target roles in the locations.
    discover_search: Mapped[bool] = mapped_column(Boolean, default=True)
    # Read the boards of companies the app came across, not only the watched ones, and keep
    # the postings that fit the target roles.
    discover_explore: Mapped[bool] = mapped_column(Boolean, default=True)
    # Add companies hiring in the user's country, from public lists (Y Combinator's startups and
    # open-jobs-data's tech companies), to
    # the companies explored.
    discover_startups: Mapped[bool] = mapped_column(Boolean, default=True)
    # ISO country code that job-site searches are run in.
    search_country: Mapped[str] = mapped_column(String(2), default="in")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    user: Mapped[User] = relationship(back_populates="preference")


class Credential(Base):
    """Connection settings per user and service. Secrets are encrypted at rest (SET-4)."""

    __tablename__ = "credentials"
    __table_args__ = (UniqueConstraint("user_id", "kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # imap / smtp / telegram / llm
    settings: Mapped[dict] = mapped_column(JSON, default=dict)  # non-secret fields
    secret_encrypted: Mapped[str | None] = mapped_column(Text, default=None)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, default=None)
    last_test_message: Mapped[str | None] = mapped_column(Text, default=None)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class SetupProgress(Base):
    """Which setup checklist steps a user has ticked off (SET-2)."""

    __tablename__ = "setup_progress"
    __table_args__ = (UniqueConstraint("user_id", "step_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    step_key: Mapped[str] = mapped_column(String(64))
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


FACT_KINDS = ("role", "project", "achievement", "skill", "education", "link", "certification")
FACT_SOURCES = ("resume", "linkedin", "user", "claude")


class Fact(Base):
    """One true thing about the user's career: the only source for generated text (FB-1, FB-2).

    Roles and projects can hold achievements (bullets) through parent_id. A skill fact is one
    group of skills, its title the group name and tags the skills.
    """

    __tablename__ = "facts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("facts.id", ondelete="CASCADE"), default=None, index=True
    )
    kind: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(300), default="")
    org: Mapped[str] = mapped_column(String(200), default="")  # company, institution, issuer
    location: Mapped[str] = mapped_column(String(120), default="")
    start: Mapped[str] = mapped_column(String(7), default="")  # YYYY or YYYY-MM
    end: Mapped[str] = mapped_column(String(7), default="")  # blank with current=True: ongoing
    current: Mapped[bool] = mapped_column(Boolean, default=False)
    text: Mapped[str] = mapped_column(Text, default="")
    metrics: Mapped[list] = mapped_column(JSON, default=list)  # ["40% faster", "2M users"]
    url: Mapped[str] = mapped_column(String(500), default="")
    tags: Mapped[list] = mapped_column(JSON, default=list)  # skills used, or a skill group
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    in_resume: Mapped[bool] = mapped_column(Boolean, default=True)
    source: Mapped[str] = mapped_column(String(20), default="user")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class ResumeContact(Base):
    """The header of the user's resume: name, headline, contact details and summary."""

    __tablename__ = "resume_contacts"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    full_name: Mapped[str] = mapped_column(String(120), default="")
    headline: Mapped[str] = mapped_column(String(200), default="")
    email: Mapped[str] = mapped_column(String(320), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    location: Mapped[str] = mapped_column(String(120), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


# --- Discovery (Milestone 3) ---------------------------------------------------------------

ATS_KINDS = ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "workday")
JOB_SOURCES = ("ats", "alert_email", "manual", "extension", "search")
MATCH_STATUSES = ("new", "shown", "saved", "dismissed")


class Company(Base):
    """A company, shared across users (DISC-1). Watching one is per user, see Watch.

    Companies named in alert emails are created too, without an ATS, so their jobs can be
    deduped and the company suggested for the watch list once an ATS board is found.
    """

    __tablename__ = "companies"
    __table_args__ = (UniqueConstraint("ats", "board_token"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    normalized_name: Mapped[str] = mapped_column(String(200), index=True)
    careers_url: Mapped[str] = mapped_column(String(500), default="")
    ats: Mapped[str | None] = mapped_column(String(20), default=None)
    board_token: Mapped[str | None] = mapped_column(String(120), default=None)
    # When the ATS was last looked for (for companies first seen in alerts).
    ats_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    next_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    poll_ok: Mapped[bool | None] = mapped_column(Boolean, default=None)
    poll_message: Mapped[str] = mapped_column(Text, default="")
    fail_count: Mapped[int] = mapped_column(Integer, default=0)
    open_jobs: Mapped[int] = mapped_column(Integer, default=0)
    # How the app first came across it, when nobody added it: alert / search /
    # startups / companies (the two public lists).
    found_via: Mapped[str] = mapped_column(String(20), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Watch(Base):
    """A company on one user's watch list."""

    __tablename__ = "watches"
    __table_args__ = (UniqueConstraint("user_id", "company_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SuggestionDismissal(Base):
    """A watch-list suggestion the user turned down (DISC-6). Suggestions themselves are
    worked out when asked for: companies in the user's alerts that have a supported board."""

    __tablename__ = "suggestion_dismissals"
    __table_args__ = (UniqueConstraint("user_id", "company_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Job(Base):
    """One posting, deduped across sources by company, title and location (DISC-5)."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(300))
    location: Mapped[str] = mapped_column(String(300), default="")
    work_mode: Mapped[str | None] = mapped_column(String(10), default=None)
    url: Mapped[str] = mapped_column(String(1000), default="")
    jd_text: Mapped[str] = mapped_column(Text, default="")
    # Only the alert snippet is known; the full description couldn't be fetched (DISC-4).
    partial: Mapped[bool] = mapped_column(Boolean, default=True)
    jd_fetch_attempts: Mapped[int] = mapped_column(Integer, default=0)
    # What the AI read from the description (MATCH-1); see app/matching/parse.py.
    jd_parsed: Mapped[dict | None] = mapped_column(JSON, default=None)
    # When anything the fit score reads last changed (title, location, description, parse),
    # so only those jobs are scored again. Kept up to date by the listeners below.
    match_inputs_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    dedupe_key: Mapped[str] = mapped_column(String(400), index=True)
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class JobSource(Base):
    """Where a job was seen: an ATS board, an alert email, a manual add. Many per job."""

    __tablename__ = "job_sources"
    __table_args__ = (UniqueConstraint("site", "source_ref"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(20))  # ats / alert_email / manual / extension
    # greenhouse, lever, ... for ATS; linkedin, naukri, ... for alerts; the host for manual adds
    site: Mapped[str] = mapped_column(String(40))
    source_ref: Mapped[str] = mapped_column(String(300))  # the site's job id, else the URL
    url: Mapped[str] = mapped_column(String(1000), default="")
    # Who saw it, for alert emails and manual adds; empty for ATS boards (shared).
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), default=None, index=True
    )
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


def _job_inputs_changed(target: Job, value, oldvalue, initiator) -> None:
    if value != oldvalue:
        target.match_inputs_at = utcnow()


for _attr in (Job.title, Job.location, Job.work_mode, Job.jd_text, Job.partial, Job.jd_parsed):
    event.listen(_attr, "set", _job_inputs_changed)


class Match(Base):
    """A job in one user's inbox, with its fit score and reasons (MATCH-2, MATCH-3)."""

    __tablename__ = "matches"
    __table_args__ = (
        UniqueConstraint("user_id", "job_id"),
        Index("ix_matches_user_score", "user_id", "score"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    # watch / alert_email / manual / extension / search (a job-site search) / explore (a board
    # the app found)
    via: Mapped[str] = mapped_column(String(20))
    score: Mapped[int | None] = mapped_column(Integer, default=None)
    # [{"good": true, "text": "Matches 5 of 6 required skills: ..."}]
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    # "ai" when scored from the AI's reading of the description, else "keywords".
    score_source: Mapped[str | None] = mapped_column(String(10), default=None)
    # The job's requirements are known. Otherwise the score is a guess from the title and a few
    # words, 50 at most, and the job is listed as "Not checked".
    checked: Mapped[bool] = mapped_column(Boolean, default=False)
    # 0 to 100: orders jobs with the same score (nice-to-have skills, include keywords, pay).
    bonus: Mapped[int] = mapped_column(Integer, default=0)
    # The score under the rules before December 2026, to compare the two on real jobs.
    previous_score: Mapped[int | None] = mapped_column(Integer, default=None)
    # A hard filter from preferences ruled it out (MATCH-3); reasons say which.
    filtered: Mapped[bool] = mapped_column(Boolean, default=False)
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    digested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # When a digest listed it as "Not checked". It can still be sent as a match once it's read.
    unchecked_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    # When the instant Telegram message about it went out (NOT-5).
    alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    status: Mapped[str] = mapped_column(String(12), default="new")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class MailCursor(Base):
    """How far the alert reader got in one user's job inbox (DISC-3)."""

    __tablename__ = "mail_cursors"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    uidvalidity: Mapped[int | None] = mapped_column(Integer, default=None)
    last_uid: Mapped[int] = mapped_column(Integer, default=0)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_ok: Mapped[bool | None] = mapped_column(Boolean, default=None)
    last_message: Mapped[str] = mapped_column(Text, default="")
    emails_read: Mapped[int] = mapped_column(Integer, default=0)
    alerts_parsed: Mapped[int] = mapped_column(Integer, default=0)
    jobs_found: Mapped[int] = mapped_column(Integer, default=0)
    # Alert emails whose jobs couldn't be read, newest first: [{"subject","from","at"}]
    unparsed: Mapped[list] = mapped_column(JSON, default=list)
    # Which version of the email parsers read the inbox. A newer one re-reads recent mail once,
    # so emails an older one couldn't read get another try.
    parser_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


# --- Matching and digest (Milestone 4) -----------------------------------------------------


class MatchState(Base):
    """Per user: what the scores were computed from, and the last daily digest (NOT-1)."""

    __tablename__ = "match_states"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # Hash of the preferences and skills scoring reads; when it changes, everything is rescored.
    profile_sig: Mapped[str] = mapped_column(String(64), default="")
    profile_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    last_scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    digest_date: Mapped[str] = mapped_column(String(10), default="")  # YYYY-MM-DD, user's time
    digest_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    digest_ok: Mapped[bool | None] = mapped_column(Boolean, default=None)
    digest_message: Mapped[str] = mapped_column(Text, default="")
    # When a digest last reminded the user to re-upload their LinkedIn profile (COACH-6).
    coach_reminded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )


# --- Proactive discovery ---------------------------------------------------------------------


class SourceState(Base):
    """One user's runs of one proactive source: a job-site search or the startup list."""

    __tablename__ = "source_states"
    __table_args__ = (UniqueConstraint("user_id", "source"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(20))  # a search site, startups or companies
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_ok: Mapped[bool | None] = mapped_column(Boolean, default=None)
    last_message: Mapped[str] = mapped_column(Text, default="")
    fail_count: Mapped[int] = mapped_column(Integer, default=0)
    # Totals over every run: results read, and jobs that joined the inbox.
    results: Mapped[int] = mapped_column(Integer, default=0)
    added: Mapped[int] = mapped_column(Integer, default=0)


# --- Tailoring and LinkedIn coach (Milestone 5) -----------------------------------------------

DOCUMENT_KINDS = ("tailored_resume", "linkedin_audit")


class Document(Base):
    """A saved version of something generated for the user: a tailored resume the user
    approved (TAIL-3, TAIL-5) or a LinkedIn profile audit (COACH-2 to COACH-4).

    The content is stored, not a file: a tailored resume keeps the exact text it was rendered
    from, so its PDF can be produced again byte for byte, and the fact ids every line came from.
    """

    __tablename__ = "documents"
    __table_args__ = (Index("ix_documents_user_kind", "user_id", "kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    job_id: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), default=None, index=True
    )
    title: Mapped[str] = mapped_column(String(300), default="")
    fact_ids: Mapped[list] = mapped_column(JSON, default=list)
    content: Mapped[dict] = mapped_column(JSON, default=dict)
    # When the user said they sent this version with an application. A sent version is kept
    # as it is: it can't be deleted.
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --- Application tracking (Milestone 6) -------------------------------------------------------

APPLICATION_STATES = (
    "saved", "applying", "applied", "screening", "interview", "offer", "rejected", "withdrawn",
    "ghosted",
)  # fmt: skip
EMAIL_KINDS = ("received", "rejection", "assessment", "interview", "offer", "other")
EVENT_KINDS = ("email", "status_change", "reminder")


class Application(Base):
    """One job the user is applying or applied to (TRK-1, TRK-5), with the exact resume
    version sent (TAIL-5)."""

    __tablename__ = "applications"
    __table_args__ = (UniqueConstraint("user_id", "job_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    state: Mapped[str] = mapped_column(String(12), default="applying")
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # The last thing that happened: a status change or an email about it. Ghosting counts
    # from here (TRK-4).
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # When to follow up if nothing is heard, and when the digest last reminded about it.
    follow_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    notes: Mapped[str] = mapped_column(Text, default="")
    # [{"name": "", "email": "", "role": ""}]
    contacts: Mapped[list] = mapped_column(JSON, default=list)
    # [{"at": "2026-12-20T15:00:00+05:30", "title": "Technical round", "note": ""}]
    interviews: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class ApplicationEvent(Base):
    """The audit trail of tracking: status changes, emails read from the job inbox, and
    follow-up reminders. An email the app couldn't place or isn't sure about waits for the
    user's review (TRK-2, TRK-3); it has no application until the user links one."""

    __tablename__ = "application_events"
    __table_args__ = (
        Index("ix_application_events_user_review", "user_id", "needs_review"),
        Index("ix_application_events_user_msg", "user_id", "email_msg_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    application_id: Mapped[int | None] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), default=None, index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    # For status changes: from and to; who made it: user / email / auto (ghosting).
    from_state: Mapped[str] = mapped_column(String(12), default="")
    to_state: Mapped[str] = mapped_column(String(12), default="")
    source: Mapped[str] = mapped_column(String(10), default="user")
    # For emails.
    email_msg_id: Mapped[str] = mapped_column(String(300), default="")
    email_from: Mapped[str] = mapped_column(String(320), default="")
    email_subject: Mapped[str] = mapped_column(String(300), default="")
    email_snippet: Mapped[str] = mapped_column(Text, default="")
    email_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    classification: Mapped[str] = mapped_column(String(12), default="")
    confidence: Mapped[float | None] = mapped_column(default=None)
    # "rules" or "ai": what classified it.
    classified_by: Mapped[str] = mapped_column(String(8), default="")
    # The status the email points to, for review or undo.
    suggested_state: Mapped[str] = mapped_column(String(12), default="")
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    # accepted / ignored once the user reviewed it; auto when it moved the status on its own.
    resolution: Mapped[str] = mapped_column(String(10), default="")
    # When the instant Telegram alert went out (NOT-3).
    alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
