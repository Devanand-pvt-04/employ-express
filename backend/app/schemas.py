import re
from datetime import datetime
from typing import Literal
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

WorkMode = Literal["remote", "hybrid", "onsite"]


def _clean_list(values: list[str]) -> list[str]:
    """Trim, drop blanks and case-insensitive duplicates, keep order."""
    seen: set[str] = set()
    out: list[str] = []
    for v in values:
        v = v.strip()
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
    return out


# --- auth --------------------------------------------------------------------


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=120)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    display_name: str
    timezone: str


class AccountUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    timezone: str | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        if v is not None and v not in available_timezones():
            raise ValueError("Unknown timezone")
        return v


class InstanceInfo(BaseModel):
    users: int
    max_users: int
    signup_open: bool


# --- preferences -------------------------------------------------------------


class Role(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    synonyms: list[str] = Field(default_factory=list)

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Role title can't be blank")
        return v

    @field_validator("synonyms")
    @classmethod
    def _syn(cls, v: list[str]) -> list[str]:
        return _clean_list(v)


class PreferencesIn(BaseModel):
    roles: list[Role] = Field(default_factory=list)
    stacks: list[str] = Field(default_factory=list)
    exp_min: float | None = Field(default=None, ge=0, le=50)
    exp_max: float | None = Field(default=None, ge=0, le=50)
    locations: list[str] = Field(default_factory=list)
    work_modes: list[WorkMode] = Field(default_factory=list)
    notice_period_days: int | None = Field(default=None, ge=0, le=365)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    current_ctc: float | None = Field(default=None, ge=0)
    expected_ctc: float | None = Field(default=None, ge=0)
    include_keywords: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    excluded_companies: list[str] = Field(default_factory=list)
    score_threshold: int = Field(default=60, ge=0, le=100)
    digest_size: int = Field(default=15, ge=1, le=100)
    digest_time: str = Field(default="08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    notify_email: bool = True
    notify_telegram: bool = True
    ghosted_after_days: int = Field(default=21, ge=1, le=180)
    follow_up_after_days: int = Field(default=7, ge=0, le=90)
    auto_move_status: bool = True
    notify_instant: bool = True
    notify_matches: bool = True
    alert_threshold: int = Field(default=80, ge=0, le=100)
    discover_search: bool = True
    discover_explore: bool = True
    discover_startups: bool = True
    search_country: str = Field(default="in", pattern=r"^[A-Za-z]{2}$")

    @field_validator("search_country")
    @classmethod
    def _country(cls, v: str) -> str:
        return v.lower()

    @field_validator(
        "stacks", "locations", "include_keywords", "exclude_keywords", "excluded_companies"
    )
    @classmethod
    def _lists(cls, v: list[str]) -> list[str]:
        return _clean_list(v)

    @field_validator("work_modes")
    @classmethod
    def _modes(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str) -> str:
        return v.upper()

    @model_validator(mode="after")
    def _ranges(self) -> "PreferencesIn":
        if self.exp_min is not None and self.exp_max is not None and self.exp_min > self.exp_max:
            raise ValueError("Minimum experience can't be more than maximum experience")
        seen: set[str] = set()
        roles: list[Role] = []
        for r in self.roles:
            if r.title.lower() not in seen:
                seen.add(r.title.lower())
                roles.append(r)
        self.roles = roles
        return self


class PreferencesOut(PreferencesIn):
    model_config = ConfigDict(from_attributes=True)

    updated_at: datetime | None = None


# --- setup checklist ---------------------------------------------------------


class SetupStepOut(BaseModel):
    key: str
    group: str
    title: str
    why: str
    how_to: list[str]
    links: list[dict[str, str]]
    optional: bool
    auto: str | None  # connection kind that completes this step automatically
    done: bool


class SetupStepUpdate(BaseModel):
    done: bool


# --- connections -------------------------------------------------------------

ConnectionKind = Literal["imap", "smtp", "telegram", "llm", "adzuna", "jooble"]


class ConnectionIn(BaseModel):
    """Non-secret settings plus an optional new secret.

    Leave `secret` out to keep the stored one; send an empty string to clear it.
    """

    settings: dict[str, str | int | bool | None] = Field(default_factory=dict)
    secret: str | None = None


class ConnectionOut(BaseModel):
    kind: ConnectionKind
    settings: dict
    has_secret: bool
    last_test_ok: bool | None
    last_test_message: str | None
    last_tested_at: datetime | None


class CheckResult(BaseModel):
    ok: bool
    message: str
    detail: str | None = None


# --- profile: fact bank, import, prompt pack -----------------------------------

FactKind = Literal["role", "project", "achievement", "skill", "education", "link", "certification"]
FactSource = Literal["resume", "linkedin", "user", "claude"]
PARENT_KINDS = ("role", "project")

_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    )
}


def normalize_date(value: str | None) -> str:
    """Turn '2024-03', '03/2024', 'Mar 2024', 'March, 2024' or '2024' into YYYY-MM or YYYY.

    Words like 'Present' become blank (the caller sets current). Unknown text becomes blank
    rather than failing an import.
    """
    v = (value or "").strip().lower().replace(",", " ").replace(".", " ")
    if not v:
        return ""
    if m := re.fullmatch(r"(\d{4})[-/](\d{1,2})(?:[-/]\d{1,2})?", v):
        year, month = int(m[1]), int(m[2])
    elif m := re.fullmatch(r"(\d{1,2})[-/ ](\d{4})", v):
        month, year = int(m[1]), int(m[2])
    elif m := re.fullmatch(r"([a-z]{3,9})\s*'?\s*(\d{4}|\d{2})", v):
        month = _MONTHS.get(m[1][:3], 0)
        year = int(m[2]) if len(m[2]) == 4 else 2000 + int(m[2])
        if not month:
            return ""
    elif m := re.fullmatch(r"(\d{4})", v):
        return m[1]
    else:
        return ""
    if not (1 <= month <= 12 and 1900 <= year <= 2100):
        return ""
    return f"{year:04d}-{month:02d}"


def is_present(value: str | None) -> bool:
    return (value or "").strip().lower() in {"present", "current", "now", "till date", "ongoing"}


class FactBase(BaseModel):
    kind: FactKind
    title: str = Field(default="", max_length=300)
    org: str = Field(default="", max_length=200)
    location: str = Field(default="", max_length=120)
    start: str = ""
    end: str = ""
    current: bool = False
    text: str = Field(default="", max_length=4000)
    metrics: list[str] = Field(default_factory=list)
    url: str = Field(default="", max_length=500)
    tags: list[str] = Field(default_factory=list)
    in_resume: bool = True

    @field_validator("title", "org", "location", "text", "url")
    @classmethod
    def _strip(cls, v: str) -> str:
        return (v or "").strip()

    @field_validator("metrics", "tags")
    @classmethod
    def _lists(cls, v: list[str]) -> list[str]:
        return _clean_list(v)

    @model_validator(mode="after")
    def _dates(self):
        if is_present(self.end):
            self.current = True
        self.start = normalize_date(self.start)
        self.end = "" if self.current else normalize_date(self.end)
        if not (self.title or self.text or self.tags or self.url):
            raise ValueError("A fact needs a title, text, skills or a link")
        return self


class FactIn(FactBase):
    """A fact to save. Achievements may name their role or project in parent_id."""

    parent_id: int | None = None


class FactUpdate(BaseModel):
    """Fields to change on a fact; leave a field out to keep it."""

    title: str | None = Field(default=None, max_length=300)
    org: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=120)
    start: str | None = None
    end: str | None = None
    current: bool | None = None
    text: str | None = Field(default=None, max_length=4000)
    metrics: list[str] | None = None
    url: str | None = Field(default=None, max_length=500)
    tags: list[str] | None = None
    in_resume: bool | None = None
    sort_order: int | None = None


class FactOut(FactBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    parent_id: int | None
    sort_order: int
    source: FactSource
    verified_at: datetime | None
    updated_at: datetime | None

    @model_validator(mode="after")
    def _dates(self):  # stored values are already clean; don't re-validate
        return self


class FactDraft(FactBase):
    """A fact found in an import or proposed by Claude, not saved yet. Roles and projects carry
    their achievements as children."""

    children: list["FactDraft"] = Field(default_factory=list)


class ContactIn(BaseModel):
    full_name: str = Field(default="", max_length=120)
    headline: str = Field(default="", max_length=200)
    email: str = Field(default="", max_length=320)
    phone: str = Field(default="", max_length=40)
    location: str = Field(default="", max_length=120)
    summary: str = Field(default="", max_length=3000)

    @field_validator("*")
    @classmethod
    def _strip(cls, v: str) -> str:
        return (v or "").strip()


class ContactOut(ContactIn):
    model_config = ConfigDict(from_attributes=True)


class ProfileOut(BaseModel):
    contact: ContactOut
    facts: list[FactOut]


class ImportPreview(BaseModel):
    source: FactSource
    contact: ContactIn
    facts: list[FactDraft]
    used_ai: bool
    warnings: list[str]


class ImportApply(BaseModel):
    source: FactSource = "resume"
    contact: ContactIn | None = None  # blank fields keep what is saved
    facts: list[FactDraft] = Field(default_factory=list)
    # Delete facts that came from a resume or LinkedIn import before adding these.
    replace_imported: bool = False


class PromptPackIn(BaseModel):
    jds: list[str] = Field(default_factory=list, max_length=5)
    goal: str = Field(default="", max_length=1000)


class PromptPackOut(BaseModel):
    text: str
    fact_count: int


class ProposedChange(BaseModel):
    op: Literal["add", "update", "delete"]
    fact_id: int | None = None
    before: FactOut | None = None
    after: FactDraft | None = None
    parent_id: int | None = None
    reason: str = ""
    warnings: list[str] = Field(default_factory=list)


class PromptReplyIn(BaseModel):
    reply: str = Field(min_length=2, max_length=200_000)


class PromptReplyPreview(BaseModel):
    changes: list[ProposedChange]
    errors: list[str]


class ApplyChangesIn(BaseModel):
    changes: list[ProposedChange]


class ApplyResult(BaseModel):
    added: int = 0
    updated: int = 0
    deleted: int = 0


# --- discovery (Milestone 3) ---------------------------------------------------------------

MatchStatus = Literal["new", "shown", "saved", "dismissed"]


class WatchIn(BaseModel):
    name: str = Field(default="", max_length=200)
    careers_url: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def _one(self):
        self.name, self.careers_url = self.name.strip(), self.careers_url.strip()
        if not self.name and not self.careers_url:
            raise ValueError("Give the company's name or its careers page link")
        if self.careers_url and not re.match(r"^https?://", self.careers_url):
            self.careers_url = "https://" + self.careers_url
        return self


class CompanyOut(BaseModel):
    id: int
    name: str
    careers_url: str
    ats: str | None
    ats_label: str | None
    board_token: str | None
    board_url: str | None
    last_polled_at: datetime | None
    next_poll_at: datetime | None
    poll_ok: bool | None
    poll_message: str
    open_jobs: int


class WatchResult(BaseModel):
    company: CompanyOut
    message: str
    new_jobs: int = 0


class SuggestionOut(BaseModel):
    company: CompanyOut
    alert_jobs: int  # jobs of yours there: from alerts, searches and exploring
    found_via: str = ""  # alert / search / startups / companies / explore


class JobSourceOut(BaseModel):
    source: str
    site: str
    label: str
    url: str


class JobOut(BaseModel):
    id: int
    title: str
    company: str
    company_id: int
    location: str
    work_mode: str | None
    url: str
    partial: bool
    posted_at: datetime | None
    first_seen: datetime
    changed_at: datetime | None
    closed_at: datetime | None
    status: MatchStatus
    via: str
    sources: list[JobSourceOut]
    score: int | None = None
    score_source: str | None = None  # ai / keywords
    checked: bool = False  # the job's requirements are known
    previous_score: int | None = None  # under the rules before December 2026
    filtered: bool = False
    reasons: list[dict] = Field(default_factory=list)
    # The job's application in the tracker, if any (Milestone 6).
    application_id: int | None = None
    application_state: str | None = None


class JobDetail(JobOut):
    jd_text: str
    parsed: dict | None = None


class JobPage(BaseModel):
    items: list[JobOut]
    total: int


class JobStatusIn(BaseModel):
    status: MatchStatus


class BulkStatusIn(BaseModel):
    job_ids: list[int] = Field(min_length=1, max_length=200)
    status: MatchStatus
    only_new: bool = False  # "mark as read" leaves saved and dismissed jobs alone


class BulkStatusOut(BaseModel):
    updated: int


class ManualJobIn(BaseModel):
    url: str = Field(default="", max_length=1000)
    title: str = Field(default="", max_length=300)
    company: str = Field(default="", max_length=200)
    location: str = Field(default="", max_length=300)
    jd_text: str = Field(default="", max_length=60000)

    @model_validator(mode="after")
    def _some(self):
        self.url = self.url.strip()
        if self.url and not re.match(r"^https?://", self.url):
            self.url = "https://" + self.url
        if not self.url and not self.jd_text.strip():
            raise ValueError("Paste the job's link or its description")
        return self


class JobPageIn(BaseModel):
    """A job page read by the browser extension."""

    model_config = ConfigDict(str_strip_whitespace=True)

    url: str = Field(max_length=2000, pattern=r"^https?://[^/\s]")
    title: str = Field(min_length=1, max_length=300)
    company: str = Field(min_length=1, max_length=200)
    location: str = Field(default="", max_length=300)
    jd_text: str = Field(default="", max_length=60000)


class CapturedJob(JobOut):
    created: bool  # new to the app, not one it already had from an alert or a board
    description_added: bool  # a job it had gained its description from this page


class AdapterHealth(BaseModel):
    ats: str
    label: str
    companies: int
    failing: int
    last_polled_at: datetime | None


class InboxStatus(BaseModel):
    configured: bool
    last_run_at: datetime | None
    last_ok: bool | None
    last_message: str
    emails_read: int
    alerts_parsed: int
    jobs_found: int
    unparsed: list[dict]


class SourceHealth(BaseModel):
    """One proactive source for one user (DISC-8 to DISC-10)."""

    source: str
    label: str
    enabled: bool
    needs_key: bool
    has_key: bool
    last_run_at: datetime | None
    next_run_at: datetime | None
    last_ok: bool | None
    last_message: str
    results: int
    added: int


class ExploreHealth(BaseModel):
    enabled: bool
    companies: int  # boards the app reads that you don't watch
    startups_listed: int  # companies from the public lists
    startups_with_board: int
    jobs: int  # jobs in your inbox from searches and exploring


class DiscoveryStatus(BaseModel):
    inbox: InboxStatus
    adapters: list[AdapterHealth]
    ai_available: bool
    sources: list[SourceHealth] = []
    explore: ExploreHealth | None = None


class RunResult(BaseModel):
    message: str
    new_jobs: int


# --- matching and digest (Milestone 4) -----------------------------------------------------


class MatchingStatus(BaseModel):
    scored: int
    unscored: int
    ai_read: int  # jobs in the inbox whose description the AI has read
    above_threshold: int
    ai_available: bool
    email_ready: bool
    telegram_ready: bool
    last_scored_at: datetime | None
    digest_sent_at: datetime | None
    digest_ok: bool | None
    digest_message: str
    next_digest_at: datetime | None
    digest_due: bool = False  # goes out with the next hourly run


class DigestPreview(BaseModel):
    subject: str
    text: str
    jobs: int
    more: int


class DigestTestResult(BaseModel):
    ok: bool
    message: str


# --- tailoring (Milestone 5) -----------------------------------------------------------------


class PlanBullet(BaseModel):
    fact_id: int
    text: str = Field(max_length=1000)


class PlanItem(BaseModel):
    fact_id: int
    bullets: list[PlanBullet] = Field(default_factory=list, max_length=30)


class PlanSkills(BaseModel):
    fact_id: int
    tags: list[str] = Field(default_factory=list, max_length=100)


class TailorPlan(BaseModel):
    """Which facts a tailored resume shows, in what order, with the text of each bullet."""

    v: int = 1
    summary: str = Field(default="", max_length=3000)
    summary_fact_ids: list[int] = Field(default_factory=list, max_length=100)
    items: list[PlanItem] = Field(default_factory=list, max_length=200)
    skills: list[PlanSkills] = Field(default_factory=list, max_length=50)
    extra_skills: list[str] = Field(default_factory=list, max_length=30)


class BulletChange(BaseModel):
    """What tailoring did to one bullet (fact_id) or the summary (fact_id None)."""

    fact_id: int | None
    original: str
    text: str
    note: str = ""  # why a rewrite was turned down


class GapTerm(BaseModel):
    term: str
    required: bool
    fact_ids: list[int] = []  # for missing but true: the facts that show it


class GapReport(BaseModel):
    present: list[GapTerm]
    missing_true: list[GapTerm]
    missing_untrue: list[GapTerm]


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    job_id: int | None
    title: str
    created_at: datetime
    sent_at: datetime | None


class TailorPreview(BaseModel):
    job_id: int
    title: str
    company: str
    used_ai: bool
    plan: TailorPlan
    master: dict  # the master resume, for the side-by-side diff
    tailored: dict
    changes: list[BulletChange]
    gap: GapReport
    warnings: list[str]
    documents: list[DocumentOut]


class RenderedPlan(BaseModel):
    plan: TailorPlan
    data: dict
    gap: GapReport


class TailoredDocument(DocumentOut):
    plan: TailorPlan
    data: dict
    gap: GapReport | None = None


class SentIn(BaseModel):
    sent: bool = True


# --- LinkedIn coach (Milestone 5) ------------------------------------------------------------


class LinkedInPosition(BaseModel):
    title: str = Field(default="", max_length=300)
    company: str = Field(default="", max_length=300)
    location: str = Field(default="", max_length=200)
    start: str = ""
    end: str = ""
    current: bool = False
    description: str = Field(default="", max_length=6000)


class LinkedInProfile(BaseModel):
    """What was read from the uploaded profile (COACH-1)."""

    source: Literal["pdf", "export"] = "pdf"
    name: str = Field(default="", max_length=200)
    headline: str = Field(default="", max_length=400)
    location: str = Field(default="", max_length=200)
    about: str = Field(default="", max_length=6000)
    skills: list[str] = Field(default_factory=list)
    top_skills: list[str] = Field(default_factory=list)  # shown on the PDF's Top Skills
    positions: list[LinkedInPosition] = Field(default_factory=list)
    education: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)


class CoachEdit(BaseModel):
    """One copy-paste edit for the profile, traceable to facts (COACH-4)."""

    id: str
    section: str  # Headline, About, Experience, Skills, Location, Education
    title: str
    current: str = ""
    suggested: str = ""
    why: str = ""
    fact_ids: list[int] = []
    applied_at: datetime | None = None


class CoachIssue(BaseModel):
    """A place where the fact bank, resume and LinkedIn disagree (COACH-5)."""

    id: str
    area: str  # title, dates, skills, location, missing
    text: str
    linkedin: str = ""
    fact_bank: str = ""
    fact_ids: list[int] = []
    # What the user can do in the app: add LinkedIn's skills or position to the fact bank.
    add_skills: list[str] = []
    add_role: LinkedInPosition | None = None


class JdSkill(BaseModel):
    """How often a skill came up in the user's saved jobs (COACH-3)."""

    skill: str
    count: int
    on_linkedin: bool
    in_fact_bank: bool


class CoachAudit(BaseModel):
    id: int
    created_at: datetime
    profile: LinkedInProfile
    edits: list[CoachEdit]
    issues: list[CoachIssue]
    jd_skills: list[JdSkill]
    jd_basis: str
    notes: list[str] = []


class CoachEditIn(BaseModel):
    applied: bool = True


class CoachStatus(BaseModel):
    last_audit_at: datetime | None
    applied: int
    edits: int
    reminder: str  # why it's time to re-upload, or ""


# --- application tracking (Milestone 6) --------------------------------------------------------

ApplicationState = Literal[
    "saved", "applying", "applied", "screening", "interview", "offer", "rejected", "withdrawn",
    "ghosted",
]  # fmt: skip


class ContactItem(BaseModel):
    name: str = Field(default="", max_length=120)
    email: str = Field(default="", max_length=320)
    role: str = Field(default="", max_length=120)


class InterviewItem(BaseModel):
    at: datetime
    title: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=1000)


class ApplicationIn(BaseModel):
    job_id: int
    state: Literal["saved", "applying", "applied"] = "applying"
    document_id: int | None = None


class ApplicationPatch(BaseModel):
    """Only the fields sent are changed; send follow_up_at or document_id as null to clear."""

    state: ApplicationState | None = None
    notes: str | None = Field(default=None, max_length=20000)
    contacts: list[ContactItem] | None = Field(default=None, max_length=20)
    interviews: list[InterviewItem] | None = Field(default=None, max_length=20)
    follow_up_at: datetime | None = None
    document_id: int | None = None


class AppDocument(BaseModel):
    id: int
    title: str
    created_at: datetime
    sent_at: datetime | None


class ApplicationOut(BaseModel):
    id: int
    job_id: int
    title: str
    company: str
    location: str
    url: str
    job_closed: bool
    state: ApplicationState
    applied_at: datetime | None
    last_event_at: datetime | None
    follow_up_at: datetime | None
    follow_up_due: bool
    notes: str
    contacts: list[ContactItem]
    interviews: list[InterviewItem]
    document: AppDocument | None
    review: int  # emails about it waiting for review
    created_at: datetime


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    application_id: int | None
    kind: str
    from_state: str
    to_state: str
    source: str
    email_from: str
    email_subject: str
    email_snippet: str
    email_at: datetime | None
    classification: str
    confidence: float | None
    classified_by: str
    suggested_state: str
    needs_review: bool
    resolution: str
    created_at: datetime
    can_undo: bool = False


class ApplicationDetail(ApplicationOut):
    events: list[EventOut]
    documents: list[AppDocument]  # tailored versions for this job, newest first


class SavedJobOut(BaseModel):
    job_id: int
    title: str
    company: str
    location: str
    url: str
    score: int | None


class TrackerBoard(BaseModel):
    applications: list[ApplicationOut]
    saved_jobs: list[SavedJobOut]  # saved in the Jobs inbox, not tracked yet
    review: int


class AppChoice(BaseModel):
    id: int
    label: str
    state: str


class ReviewItem(EventOut):
    application: AppChoice | None
    candidates: list[AppChoice]


class ReviewAction(BaseModel):
    action: Literal["accept", "ignore"]
    application_id: int | None = None
    state: ApplicationState | None = None


class TrackerSummary(BaseModel):
    review: int
    follow_ups_due: int


# --- Today page ------------------------------------------------------------------------


class HomeSetup(BaseModel):
    done: int
    required: int
    next_key: str | None
    next_title: str | None
    has_roles: bool


class HomeCounts(BaseModel):
    good_matches: int  # open, untracked jobs at or above the digest threshold
    unread_matches: int  # ...of which not opened yet
    follow_ups_due: int
    review: int
    active_applications: int
    upcoming_interviews: int


class HomeApp(BaseModel):
    application_id: int
    title: str
    company: str
    state: str
    applied_at: datetime | None
    follow_up_at: datetime | None


class HomeInterview(BaseModel):
    application_id: int
    title: str
    company: str
    at: datetime
    round: str


class HomeDigest(BaseModel):
    enabled: bool
    channels: list[str]
    next_at: datetime | None
    sent_at: datetime | None
    ok: bool | None
    message: str


class HomeInbox(BaseModel):
    configured: bool
    last_run_at: datetime | None
    last_ok: bool | None
    message: str


class HomeOut(BaseModel):
    setup: HomeSetup
    counts: HomeCounts
    top_matches: list[JobOut]
    follow_ups: list[HomeApp]
    interviews: list[HomeInterview]
    digest: HomeDigest
    inbox: HomeInbox
    ai_available: bool
    threshold: int
