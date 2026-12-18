"""Reading job alert emails (DISC-3).

One parser per sender (LinkedIn, Naukri, Indeed, Wellfound, Instahyre, Cutshort), plus links to
ATS boards in any email. Each sender is recognized by its job links, so alerts that were
forwarded from another inbox work too. A parser finds the job links, then reads the title,
company and location from the job's card in the email (HTML) or from the lines just before its
link (plain text). When a card can't be read, the AI model fills the gaps if one is set up.
"""

import email
import email.policy
import re
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import parseaddr
from urllib.parse import parse_qs, unquote, urlsplit

from bs4 import BeautifulSoup, Tag

from app.discovery.ats import LABELS as ATS_LABELS
from app.discovery.ats import parse_ats_url
from app.discovery.text import clip, fold, html_to_text, work_mode_from


@dataclass
class AlertJob:
    site: str
    external_id: str
    url: str
    title: str = ""
    company: str = ""
    location: str = ""
    snippet: str = ""
    work_mode: str | None = None

    @property
    def complete(self) -> bool:
        return bool(self.title and self.company)


@dataclass
class ParsedAlert:
    site: str | None  # the sender whose jobs were found, None if no job links
    subject: str
    sender: str
    jobs: list[AlertJob] = field(default_factory=list)
    text_for_ai: str = ""  # the email's text with each job link marked [JOB n]


SITES = {
    "linkedin": "LinkedIn",
    "naukri": "Naukri",
    "indeed": "Indeed",
    "wellfound": "Wellfound",
    "instahyre": "Instahyre",
    "cutshort": "Cutshort",
    **ATS_LABELS,
}

SENDER_DOMAINS = {
    "linkedin.com": "linkedin",
    "naukri.com": "naukri",
    "indeed.com": "indeed",
    "wellfound.com": "wellfound",
    "angel.co": "wellfound",
    "instahyre.com": "instahyre",
    "cutshort.io": "cutshort",
}

_TAIL = r"[^\s\"'<>?#]*"


def _linkedin(url: str):
    if m := re.search(r"linkedin\.com/(?:comm/)?jobs/view/(?:[^/?\s]*?-)?(\d{6,})", url):
        return m.group(1), f"https://www.linkedin.com/jobs/view/{m.group(1)}/"
    return None


_NAUKRI_JOB = re.compile(r"naukri\.com/(?:jd/)?job-listings-([a-z0-9-]+?)-(\d{9,})(?![\d])", re.I)


def _naukri(url: str):
    # Alerts link to naukri.com/jd/job-listings-<slug>-<id>; older ones to /job-listings-...
    if m := _NAUKRI_JOB.search(url):
        slug = m.group(1).lower()
        return m.group(2), f"https://www.naukri.com/job-listings-{slug}-{m.group(2)}"
    return None


_NAUKRI_YEARS = re.compile(r"-(\d+)-to-(\d+)-years?$")


def naukri_slug_title(url: str, lines: list[str]) -> str:
    """A Naukri job's title from its link, for cards whose title isn't its own text.

    The link's slug is "<title>-<company>-<locations>-<min>-to-<max>-years", so the title is the
    slug before the first card line (the company) found in it."""
    m = _NAUKRI_JOB.search(url)
    if not m:
        return ""
    core = _NAUKRI_YEARS.sub("", m.group(1).lower())
    for line in lines:
        words = re.sub(r"[^a-z0-9]+", "-", fold(line)).strip("-").split("-")
        for n in range(len(words), 0, -1):
            probe = "-".join(words[:n])
            if len(probe) >= 3 and (at := core.find("-" + probe + "-")) > 0:
                return _slug_words(core[:at])
            if len(probe) >= 3 and core.endswith("-" + probe):
                return _slug_words(core[: -len(probe) - 1])
    return ""


def _slug_words(slug: str) -> str:
    words = [w for w in slug.split("-") if w]
    return " ".join(
        w
        if w in _SMALL and i
        else _CASED.get(w) or (w.upper() if w in _ACRONYMS or len(w) == 1 else w.capitalize())
        for i, w in enumerate(words)
    )


_SMALL = {"and", "or", "of", "for", "in", "the", "to", "with", "at"}
_ACRONYMS = {
    "ai", "ml", "ui", "ux", "qa", "hr", "it", "sde", "sdet", "api", "aws", "gcp", "sql", "dba",
    "erp", "sap", "crm", "seo", "bi", "etl", "iot", "ar", "vr", "nlp", "llm", "php", "mern",
    "mean", "sre", "gis", "plc", "rpa", "tl", "vp", "cto", "ii", "iii",
}  # fmt: skip
_CASED = {"devops": "DevOps", "ios": "iOS", "net": ".NET", "javascript": "JavaScript"}


def _indeed(url: str):
    if "indeed." not in url:
        return None
    query = parse_qs(urlsplit(url).query)
    jk = (query.get("jk") or query.get("vjk") or [""])[0]
    if re.fullmatch(r"[0-9a-f]{16}", jk):
        return jk, f"https://www.indeed.com/viewjob?jk={jk}"
    return None


def _wellfound(url: str):
    if m := re.search(
        rf"(?:wellfound\.com|angel\.co)/(?:company/[^/\s]+/)?jobs/(\d+)({_TAIL})", url
    ):
        return m.group(1), f"https://wellfound.com/jobs/{m.group(1)}{m.group(2)}"
    return None


def _instahyre(url: str):
    if m := re.search(rf"instahyre\.com/(job-(\d+){_TAIL})", url):
        return m.group(2), f"https://www.instahyre.com/{m.group(1)}"
    return None


def _cutshort(url: str):
    if m := re.search(rf"cutshort\.io/job/({_TAIL})", url):
        path = m.group(1).rstrip("/")
        if path:
            return path.rsplit("-", 1)[-1], f"https://cutshort.io/job/{path}"
    return None


_MATCHERS = {
    "linkedin": _linkedin,
    "naukri": _naukri,
    "indeed": _indeed,
    "wellfound": _wellfound,
    "instahyre": _instahyre,
    "cutshort": _cutshort,
}


def _unwrap(url: str) -> list[str]:
    """The URL plus any URL wrapped inside it by a click tracker (?url=https%3A...)."""
    out = [url]
    try:
        query = parse_qs(urlsplit(url).query)
    except ValueError:
        return out
    for values in query.values():
        for v in values:
            v = unquote(v)
            if v.startswith("http"):
                out.append(v)
    return out


def match_job_link(url: str) -> tuple[str, str, str] | None:
    """(site, job id, clean URL) for a link to a job on a known site or ATS."""
    for candidate in _unwrap(url.strip()):
        for site, matcher in _MATCHERS.items():
            if hit := matcher(candidate):
                return site, hit[0], hit[1]
        ref = parse_ats_url(candidate)
        if ref and ref.job_id:
            return ref.ats, f"{ref.token}:{ref.job_id}", candidate.split("#")[0]
    return None


# --- reading a card ----------------------------------------------------------------------

_GENERIC = re.compile(
    r"^(view( job| details| all.*)?|apply( now)?|easy apply|easily apply|see (more|all).*|"
    r"more jobs.*|"
    r"save|share|new|promoted|actively recruiting|be an early applicant|\d+ (applicants?|"
    r"connections?|alumni).*|.*\bago|just now|today|posted.*|reply to recruiter|"
    r"top applicant|early applicant|hiring|unsubscribe.*|job alert.*|manage.*alerts?)$",
    re.I,
)
_NOISE = re.compile(
    r"(\byrs?\b|\byears?\b|₹|\blpa\b|\blacs?\b|\bper (annum|month)\b|\bapplicants?\b|"
    r"\bresponds?\b|\bverified\b|\brating\b|\breviews?\b|\bskills?:|\bmatch\b)",
    re.I,
)
CITIES = {
    "bengaluru", "bangalore", "mumbai", "pune", "hyderabad", "chennai", "delhi", "new delhi",
    "gurugram", "gurgaon", "noida", "kolkata", "ahmedabad", "kochi", "cochin", "jaipur",
    "indore", "chandigarh", "coimbatore", "thiruvananthapuram", "trivandrum", "mysuru", "mysore",
    "nagpur", "bhubaneswar", "vadodara", "surat", "lucknow", "visakhapatnam", "goa", "mohali",
    "india", "remote", "hybrid", "singapore", "dubai", "london", "berlin", "new york",
    "san francisco", "united states", "united kingdom", "germany", "canada", "anywhere",
}  # fmt: skip
_SEPARATORS = re.compile(r"\s+[·•|–—]\s+|\s+-\s+")


def looks_like_location(line: str) -> bool:
    words = fold(line)
    if not words or len(line) > 80:
        return False
    if any(re.search(rf"\b{re.escape(c)}\b", words) for c in CITIES):
        return True
    return bool(re.fullmatch(r"[A-Z][\w .'-]+, [A-Z][\w .'-]+(, [A-Z][\w .'-]+)?", line.strip()))


def _useful(line: str) -> bool:
    line = line.strip(" \t-•·|")
    return (
        bool(line)
        and len(line) <= 120
        and not _GENERIC.match(line)
        and "http" not in line
        and not re.fullmatch(r"[\d.,()+★*/ ]+", line)  # a rating such as "3.8" or "(120)"
    )


def fill_from_lines(job: AlertJob, lines: list[str], title_hint: str = "") -> None:
    """Title, company and location from a job card's lines, top to bottom."""
    lines = [ln.strip(" \t-•·|") for ln in lines]
    lines = [ln for ln in lines if _useful(ln)]
    if title_hint and _useful(title_hint):
        job.title = job.title or title_hint.strip()
    rest = [ln for ln in lines if fold(ln) != fold(job.title)]
    if not job.title and rest:
        job.title = rest.pop(0)
    job.snippet = clip(" · ".join(rest), 300)
    for line in rest:
        if _NOISE.search(line) and not looks_like_location(line):
            continue
        parts = [p.strip() for p in _SEPARATORS.split(line) if p.strip()]
        if len(parts) >= 2 and not job.company and looks_like_location(parts[-1]):
            # "Company · Location" (LinkedIn) or "Company - Location"
            job.company = parts[0]
            job.location = job.location or ", ".join(parts[1:])
            continue
        if looks_like_location(line):
            if not job.location:
                job.location = line
            continue
        if not job.company:
            job.company = line
    job.work_mode = work_mode_from(job.location, job.snippet)


def _card(anchor: Tag, key: str, keys_in: dict[int, set[str]]) -> Tag:
    """The largest ancestor of the anchor that holds links to this job only."""
    best: Tag = anchor
    node = anchor.parent
    while isinstance(node, Tag) and node.name not in ("body", "html", "[document]"):
        if keys_in.get(id(node), set()) - {key}:
            break
        best = node
        node = node.parent
    return best


def _anchor_text(a: Tag) -> str:
    """The link's own text; a logo's alt text doesn't count (it's usually the company). A link
    that wraps a whole card (Naukri does this) has no title of its own."""
    if a.find(["table", "tr", "td", "div", "p", "li"]) is not None:
        return ""
    if len(a.get_text("\n", strip=True).splitlines()) > 2:
        return ""
    return " ".join(a.get_text(" ", strip=True).split())


# --- whole email -------------------------------------------------------------------------


def _bodies(msg: EmailMessage) -> tuple[str, str]:
    html_body = plain_body = ""
    for part in msg.walk():
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        try:
            content = part.get_content()
        except (LookupError, ValueError, AssertionError):
            payload = part.get_payload(decode=True) or b""
            content = payload.decode("utf-8", "replace")
        if not isinstance(content, str):
            continue
        if ctype == "text/html" and not html_body:
            html_body = content
        elif ctype == "text/plain" and not plain_body:
            plain_body = content
    return html_body, plain_body


def _from_html(markup: str) -> tuple[list[AlertJob], str]:
    soup = BeautifulSoup(markup, "html.parser")
    anchors: list[tuple[Tag, tuple[str, str, str]]] = []
    for a in soup.find_all("a", href=True):
        if hit := match_job_link(a["href"]):
            anchors.append((a, hit))
    if not anchors:
        return [], ""
    # Which job keys sit under each element, to find each job's own card.
    keys_in: dict[int, set[str]] = {}
    for a, (site, jid, _url) in anchors:
        key = f"{site}:{jid}"
        node = a
        while isinstance(node, Tag):
            keys_in.setdefault(id(node), set()).add(key)
            node = node.parent
    jobs: dict[str, AlertJob] = {}
    titles: dict[str, list[str]] = {}
    first_anchor: dict[str, Tag] = {}
    for a, (site, jid, url) in anchors:
        key = f"{site}:{jid}"
        jobs.setdefault(key, AlertJob(site=site, external_id=jid, url=url))
        first_anchor.setdefault(key, a)
        text = _anchor_text(a)
        if _useful(text):
            titles.setdefault(key, []).append(text)
    order = list(jobs)
    for n, key in enumerate(order, 1):
        job = jobs[key]
        card = _card(first_anchor[key], key, keys_in)
        lines = [ln for ln in card.get_text("\n", strip=True).splitlines() if ln.strip()]
        # The title is the first useful anchor text: in alert cards the title is the link.
        hint = next(iter(titles.get(key, [])), "")
        if not hint and job.site == "naukri":
            hint = naukri_slug_title(job.url, lines)
        fill_from_lines(job, lines, hint)
        first_anchor[key].append(f" [JOB {n}]")
    return [jobs[k] for k in order], html_to_text(str(soup))


_URL = re.compile(r"https?://[^\s<>\"')\]]+")


def _from_plain(text: str) -> tuple[list[AlertJob], str]:
    jobs: dict[str, AlertJob] = {}
    marked = text
    last_end = 0
    for m in _URL.finditer(text):
        hit = match_job_link(m.group(0))
        if not hit:
            continue
        site, jid, url = hit
        key = f"{site}:{jid}"
        before = text[last_end : m.start()]
        last_end = m.end()
        if key in jobs:
            continue
        job = AlertJob(site=site, external_id=jid, url=url)
        # The job's lines are the block just above its link, after the previous one.
        block = re.split(r"\n\s*(?:-{3,}|={3,}|_{3,})?\s*\n", before.strip())[-1]
        lines = [
            re.sub(r"^\s*(view job|apply( now)?)\s*:?\s*$", "", ln, flags=re.I)
            for ln in block.splitlines()
        ]
        fill_from_lines(job, [ln for ln in lines if ln.strip()])
        jobs[key] = job
    for n, m in enumerate(reversed(list(_URL.finditer(text))), 1):
        _ = n
        hit = match_job_link(m.group(0))
        if hit:
            n_job = list(jobs).index(f"{hit[0]}:{hit[1]}") + 1
            marked = marked[: m.start()] + f"[JOB {n_job}]" + marked[m.end() :]
    return list(jobs.values()), marked


@dataclass
class Forwarded:
    """Who sent an email the user forwarded to the job inbox, from the forward's header."""

    sender: str  # address, lowercase
    sender_name: str
    subject: str


_FWD_SUBJECT = re.compile(r"^\s*(?:(?:fwd?|fw)\s*:\s*)+", re.I)
_FWD_MARK = re.compile(
    r"-{2,}\s*(?:forwarded message|original message)\s*-{2,}|^_{10,}\s*$|^begin forwarded message:",
    re.I | re.M,
)
_FWD_FIELD = re.compile(r"^[>\s*]*(from|subject)\s*:\s*(.+?)\s*$", re.I | re.M)


def forwarded(subject: str, text: str) -> Forwarded | None:
    """The original sender and subject of a forwarded email (Gmail, Outlook, Apple Mail), so a
    forward reads like the email itself. None when the email isn't a forward."""
    mark = _FWD_MARK.search(text[:20000])
    if not mark and not _FWD_SUBJECT.match(subject):
        return None
    head = text[mark.end() if mark else 0 :][:1500]
    fields: dict[str, str] = {}
    for m in _FWD_FIELD.finditer(head):
        fields.setdefault(m.group(1).lower(), m.group(2).replace("*", "").strip())
    name, addr = parseaddr(fields.get("from", ""))
    if "@" not in addr:
        # Outlook writes "From: Workable [mailto:noreply@...]" or "Name <a@b>" with markup.
        if m := re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", fields.get("from", "")):
            addr = m.group(0)
            name = fields["from"].split("<")[0].split("[")[0].strip(' "')
    if "@" not in addr:
        return None
    original = fields.get("subject") or _FWD_SUBJECT.sub("", subject)
    return Forwarded(sender=addr.lower(), sender_name=name.strip(' "'), subject=original)


def parse_alert(raw: bytes | str) -> ParsedAlert:
    if isinstance(raw, str):
        raw = raw.encode()
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    subject = str(msg.get("Subject") or "")
    sender = parseaddr(str(msg.get("From") or ""))[1].lower()
    html_body, plain_body = _bodies(msg)
    fwd = forwarded(subject, plain_body or html_to_text(html_body))
    if fwd is not None:
        sender, subject = fwd.sender, fwd.subject

    jobs, marked = _from_html(html_body) if html_body else ([], "")
    if plain_body:
        plain_jobs, plain_marked = _from_plain(plain_body)
        if not jobs:
            jobs, marked = plain_jobs, plain_marked
        else:
            by_key = {(j.site, j.external_id): j for j in plain_jobs}
            for job in jobs:
                other = by_key.get((job.site, job.external_id))
                if other and not job.complete and other.complete:
                    job.title, job.company = other.title, other.company
                    job.location = job.location or other.location
    site = None
    if jobs:
        counts: dict[str, int] = {}
        for job in jobs:
            counts[job.site] = counts.get(job.site, 0) + 1
        site = max(counts, key=counts.get)
        domain = sender.rsplit("@", 1)[-1]
        for d, s in SENDER_DOMAINS.items():
            if (domain == d or domain.endswith("." + d)) and s in counts:
                site = s
    return ParsedAlert(
        site=site, subject=subject, sender=sender, jobs=jobs, text_for_ai=clip(marked, 12000)
    )


def from_job_site(sender: str) -> str | None:
    """The job site an address belongs to (naukri for info@naukri.com), else None."""
    domain = sender.rsplit("@", 1)[-1].lower()
    for d, site in SENDER_DOMAINS.items():
        if domain == d or domain.endswith("." + d):
            return site
    return None


# Job sites also send safety notices, tips, offers and account mail. These carry no jobs, so
# they're skipped quietly instead of being reported as alerts that couldn't be read.
_PROMO = re.compile(
    r"\bsaf(?:e|er|ety)\b|\bfraud|\bscam|\bfake\b|\btips?\b|\bhow to\b|\bguide\b|webinar|"
    r"\bpremium\b|upgrade|subscri|discount|\d+% off|\bsale\b|\boffer (?:ends|expires)|"
    r"\bcourses?\b|\blearn|certific|resume (?:score|writ|service|makeover|tips)|"
    r"profile (?:views?|strength|performance|is (?:popular|incomplete)|score|update)|"
    r"(?:viewed|visited) your profile|update your (?:profile|resume)|"
    r"verif(?:y|ication)|\botp\b|password|sign[- ]?in|log ?in\b|new device|"
    r"skill test|survey|feedback|newsletter|recruiters? (?:are )?(?:view|search)|"
    r"salary (?:insights|calculator)|ambitionbox|data (?:archive|download)|terms|privacy|"
    r"happy (?:new year|diwali|holidays)|wish(?:es)?\b",
    re.I,
)


def is_promo(alert: ParsedAlert) -> bool:
    """A job site's email that isn't about jobs: a safety notice, tips, an offer, account mail."""
    return (
        not alert.jobs
        and from_job_site(alert.sender) is not None
        and bool(_PROMO.search(alert.subject))
    )


def looks_like_alert(alert: ParsedAlert) -> bool:
    """An email from a job site about jobs, even though no job links were found in it."""
    if from_job_site(alert.sender) is None or is_promo(alert):
        return False
    return bool(re.search(r"\bjobs?\b|hiring|opening|role", alert.subject, re.I))


def from_hiring_system(alert: ParsedAlert) -> bool:
    """Every job link in the email is to one company's applicant system (Workable, Greenhouse,
    ...), as in "Thanks for applying" mail. Job sites' alerts link to the job site."""
    return bool(alert.jobs) and all(j.site in ATS_LABELS for j in alert.jobs)


_COMPANY_IN_SUBJECT = re.compile(
    r"(?:appl(?:ying|ication|ied)|interest) (?:to|at|with|for .{1,80}? at)\s+(.+?)[\s.!]*$", re.I
)


def for_hiring_email(alert: ParsedAlert, subject: str) -> list[AlertJob]:
    """The jobs a hiring-system email links, named as the email names them. Its card text isn't a
    job card ("Your application for the ... job was submitted"), so the company comes from the
    subject ("Thanks for applying to Weekday AI") or the board's name in the link."""
    m = _COMPANY_IN_SUBJECT.search(subject)
    out = []
    for job in alert.jobs:
        if not job.title:
            continue
        token = job.external_id.split(":", 1)[0]
        company = m.group(1).strip() if m else token.replace("-", " ").replace("_", " ").title()
        out.append(
            AlertJob(site=job.site, external_id=job.external_id, url=job.url, title=job.title,
                     company=clip(company, 200))
        )  # fmt: skip
    return out


# A job site confirming an application the user made there ("You applied for 1 job on 16 Dec"
# from Naukri, "Deva, your application was sent to Acme" from LinkedIn). These go to the
# application tracker, not the job inbox.
_APPLIED = re.compile(
    r"^(?:.{0,40},\s*)?you(?:'ve| have)? (?:successfully )?applied (?:for|to)\b|"
    r"your application (?:was|has been) (?:sent|submitted) to\b|"
    r"application (?:sent|submitted) successfully|"
    r"\bapplied successfully\b|successfully applied",
    re.I,
)


def is_apply_confirmation(alert: ParsedAlert) -> bool:
    return from_job_site(alert.sender) is not None and bool(_APPLIED.search(alert.subject.strip()))


AI_SYSTEM = (
    "You read job alert emails. The email text marks each job link as [JOB n]. For every "
    "marker, return the job's title, company and location as written in the email, using "
    'empty strings for anything not shown. Answer JSON only: {"jobs": [{"ref": "JOB 1", '
    '"title": "", "company": "", "location": ""}]}'
)


def fill_with_ai(alert: ParsedAlert, ask) -> int:
    """Fill missing titles and companies with the AI model. `ask(system, user)` returns the
    model's JSON. Returns how many jobs it completed."""
    data = ask(AI_SYSTEM, f"Subject: {alert.subject}\n\n{alert.text_for_ai}")
    fixed = 0
    for item in data.get("jobs") or []:
        if not isinstance(item, dict):
            continue
        m = re.search(r"(\d+)", str(item.get("ref") or ""))
        if not m or not (1 <= int(m.group(1)) <= len(alert.jobs)):
            continue
        job = alert.jobs[int(m.group(1)) - 1]
        if job.complete:
            continue
        job.title = job.title or str(item.get("title") or "").strip()
        job.company = job.company or str(item.get("company") or "").strip()
        job.location = job.location or str(item.get("location") or "").strip()
        if job.complete:
            fixed += 1
    return fixed
