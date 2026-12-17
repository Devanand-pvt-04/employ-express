"""Reading emails about applications (TRK-2): what kind of email it is, and which
application it is about.

Plain-code rules come first: the phrases companies and ATSs use are few and stable. When the
rules find nothing, or find two kinds at once, the AI model reads the email if one is set up.
Linking goes by company name (sender, subject, body) and then by role title.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime

from app.discovery.text import fold, normalize_company, normalize_title

# Confidence from the rules when exactly one kind matched, and when several did.
RULE_SURE = 0.9
RULE_MIXED = 0.55

# Strongest first: an offer email may thank you for applying, a rejection usually does.
RULES: list[tuple[str, list[str]]] = [
    (
        "offer",
        [
            r"offer letter",
            r"pleased to (?:extend|make|offer) (?:you )?(?:an|the|a formal)? ?offer",
            r"(?:extend|extending|make|making) (?:you )?an offer",
            r"(?:job|employment|formal) offer",
            r"offer of employment",
        ],
    ),
    (
        "rejection",
        [
            r"unfortunately",
            r"regret to inform",
            r"not (?:to )?(?:be )?(?:move|moving) forward",
            r"(?:will|would) not be (?:proceeding|progressing|moving forward)",
            r"decided to (?:proceed|move forward|go ahead) with (?:other|another) candidates?",
            r"(?:pursue|pursuing) other candidates",
            r"position has (?:been|now been) filled",
            r"no longer (?:being )?considered",
            r"not (?:been )?selected",
            r"(?:isn't|is not|wasn't|was not) a (?:fit|match)",
            r"not a fit at this time",
        ],
    ),
    (
        "interview",
        [
            r"invit\w* you (?:to|for) (?:an? |the |your )?(?:\w+ )?(?:interview|call|chat|round)",
            r"interview (?:invitation|invite|schedul\w*|slot|confirmation|details)",
            r"(?:schedule|set up|book|arrange) (?:an? |your |the )?"
            r"(?:\w+ )?(?:interview|call|chat)",
            r"your (?:\w+ )?interview (?:with|on|is|has been|for)",
            r"(?:share|send|let us know) your availability",
            r"calendly\.com|cal\.com/|goodtime\.io",
            r"(?:shortlisted|selected) for (?:the |an? )?(?:next|first|second|\w+) (?:round|stage)",
            r"move (?:you )?(?:forward )?to the next (?:round|stage)",
        ],
    ),
    (
        "assessment",
        [
            r"complete (?:the|an|a|this|your) (?:online |technical |coding )?"
            r"(?:assessment|test|challenge|exercise|assignment)",
            r"invit\w* you to (?:take|complete|attempt)",
            r"(?:assessment|test|challenge|assignment) link",
            r"coding (?:challenge|test|exercise|round)",
            r"take[- ]home",
            r"hackerrank|hackerearth|codility|codesignal|testgorilla|mettl|imocha|coderbyte",
        ],
    ),
    (
        "received",
        [
            r"thank(?:s| you) for (?:applying|your application|submitting)",
            r"(?:we(?:'ve| have)? )?received your application",
            r"application (?:has been |was )?(?:received|submitted|sent)",
            r"your application (?:to|for) .{0,80}(?:received|submitted|was sent)",
            r"application was sent to",
        ],
    ),
]
_RULES = [(kind, [re.compile(p, re.I) for p in pats]) for kind, pats in RULES]

# Senders that send applicants mail on a company's behalf: the company name is then in the
# display name, subject or body, not the domain.
ATS_SENDERS = (
    "greenhouse.io", "greenhouse-mail.io", "lever.co", "hire.lever.co", "ashbyhq.com",
    "workablemail.com", "workable.com", "smartrecruiters.com", "myworkday.com",
    "workday.com", "icims.com", "successfactors.com", "taleo.net", "jobvite.com",
    "recruitee.com", "zohorecruit.com", "keka.com", "darwinbox.in", "freshteam.com",
    "linkedin.com", "naukri.com", "instahyre.com", "wellfound.com", "cutshort.io",
    "hirist.tech", "iimjobs.com", "indeed.com",
)  # fmt: skip
_FREE_MAIL = ("gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com")
_JOBBY = re.compile(r"applica|candida|position|\brole\b|recruit|hiring|interview|opening", re.I)


@dataclass
class Email:
    msg_id: str
    sender: str  # address, lowercase
    sender_name: str
    subject: str
    text: str  # plain text of the body
    sent_at: datetime | None = None

    @property
    def domain(self) -> str:
        return self.sender.rsplit("@", 1)[-1]


@dataclass
class Target:
    """An application an email can be about."""

    id: int
    company: str
    title: str
    state: str


@dataclass
class Verdict:
    kind: str  # one of models.EMAIL_KINDS
    confidence: float
    by: str  # rules / ai
    application_id: int | None = None
    # How sure the link is: one company and role matched (True), or a guess.
    linked_sure: bool = False
    candidates: list[int] = field(default_factory=list)


def by_rules(mail: Email) -> tuple[str, float]:
    """The kind of email from its words, and how sure that is."""
    words = f"{mail.subject}\n{mail.text[:4000]}"
    hits = [kind for kind, pats in _RULES if any(p.search(words) for p in pats)]
    if not hits:
        return "other", 0.0
    if len(hits) == 1:
        return hits[0], RULE_SURE
    # "Thank you for applying ... unfortunately" is a rejection, not two things.
    if hits[-1] == "received":
        hits = hits[:-1]
        if len(hits) == 1:
            return hits[0], RULE_SURE
    if hits[:2] == ["offer", "interview"]:  # "the offer stage follows the interview"
        return "offer", RULE_MIXED
    return hits[0], RULE_MIXED


def _compact(name: str) -> str:
    return normalize_company(name).replace(" ", "")


def company_hits(mail: Email, targets: list[Target]) -> list[Target]:
    """Applications whose company the email names: in the sender's domain or display name,
    the subject, or the body."""
    domain = mail.domain
    own_domain = not (
        any(domain == d or domain.endswith("." + d) for d in ATS_SENDERS) or domain in _FREE_MAIL
    )
    labels = set(domain.split(".")[:-1]) if own_domain else set()
    head = fold(f"{mail.sender_name} {mail.subject}")
    body = fold(mail.text[:6000])
    strong: list[Target] = []
    weak: list[Target] = []
    for t in targets:
        name = normalize_company(t.company)
        if not name:
            continue
        compact = name.replace(" ", "")
        if len(compact) >= 3 and (compact in labels or any(compact == lab for lab in labels)):
            strong.append(t)
        elif re.search(rf"\b{re.escape(name)}\b", head):
            strong.append(t)
        elif len(name) >= 4 and re.search(rf"\b{re.escape(name)}\b", body):
            weak.append(t)
    return strong or weak


def title_overlap(mail: Email, target: Target) -> float:
    words = set(normalize_title(target.title).split()) - {"senior", "junior", "i", "ii", "iii"}
    if not words:
        return 0.0
    text = set(fold(f"{mail.subject} {mail.text[:3000]}").split())
    return len(words & text) / len(words)


def link(mail: Email, targets: list[Target]) -> tuple[int | None, bool, list[int]]:
    """The application an email is about: (id, sure, candidate ids)."""
    hits = company_hits(mail, targets)
    if not hits:
        return None, False, []
    if len(hits) == 1:
        return hits[0].id, True, [hits[0].id]
    scored = sorted(((title_overlap(mail, t), t) for t in hits), key=lambda x: -x[0])
    best, runner = scored[0][0], scored[1][0]
    ids = [t.id for _, t in scored]
    if best >= 0.5 and best > runner:
        return scored[0][1].id, True, ids
    # Several applications at one company, and the email doesn't say which role.
    open_ones = [t for t in hits if t.state not in ("rejected", "withdrawn")]
    if len(open_ones) == 1:
        return open_ones[0].id, False, ids
    return None, False, ids


def worth_reading(mail: Email, targets: list[Target]) -> bool:
    """Whether an email the rules couldn't classify is worth an AI call: it names a company
    applied to, or comes from an applicant system, and reads like hiring mail."""
    domain = mail.domain
    from_ats = any(domain == d or domain.endswith("." + d) for d in ATS_SENDERS)
    jobby = bool(_JOBBY.search(f"{mail.subject} {mail.text[:3000]}"))
    return jobby and (from_ats or bool(company_hits(mail, targets)))


AI_SYSTEM = (
    "You read emails in a job seeker's inbox and say what each one means for their job "
    "applications. Kinds: received (the application was received), rejection, assessment (a "
    "test or take-home), interview (an invite or scheduling), offer, other (anything else, "
    "including newsletters, job alerts and recruiter messages that change nothing). Pick the "
    "application the email is about from the list by id, or null if none fits. JSON only: "
    '{"kind": "other", "confidence": 0.0, "application_id": null}'
)


def by_ai(mail: Email, targets: list[Target], ask) -> tuple[str, float, int | None]:
    """The AI model's reading: (kind, confidence, application id)."""
    apps = "\n".join(f"{t.id}: {t.title} at {t.company} ({t.state})" for t in targets[:40])
    prompt = (
        f"Applications:\n{apps or '(none)'}\n\nFrom: {mail.sender_name} <{mail.sender}>\n"
        f"Subject: {mail.subject}\n\n{mail.text[:5000]}"
    )
    data = ask(AI_SYSTEM, prompt)
    kind = str(data.get("kind") or "other").lower().strip()
    if kind not in ("received", "rejection", "assessment", "interview", "offer", "other"):
        kind = "other"
    try:
        conf = max(0.0, min(1.0, float(data.get("confidence") or 0)))
    except (TypeError, ValueError):
        conf = 0.0
    app_id = data.get("application_id")
    ids = {t.id for t in targets}
    try:
        app_id = int(app_id) if app_id is not None else None
    except (TypeError, ValueError):
        app_id = None
    return kind, conf, app_id if app_id in ids else None


def classify(mail: Email, targets: list[Target], ask=None) -> Verdict:
    """What the email means, and for which application. `ask(system, user)` is the AI model,
    or None."""
    kind, conf = by_rules(mail)
    app_id, sure, cands = link(mail, targets)
    by = "rules"
    unsure = kind == "other" or conf < RULE_SURE
    if ask is not None and unsure and (kind != "other" or worth_reading(mail, targets)):
        ai_kind, ai_conf, ai_app = by_ai(mail, targets, ask)
        if kind == "other" or ai_kind == kind or ai_conf >= 0.7:
            kind, conf, by = ai_kind, ai_conf, "ai"
            if kind == "other":
                conf = 0.0
        if app_id is None and ai_app is not None:
            app_id, sure = ai_app, False
            cands = cands or [ai_app]
        elif app_id is not None and ai_app == app_id:
            sure = True
    return Verdict(kind, conf, by, app_id, sure, cands)
