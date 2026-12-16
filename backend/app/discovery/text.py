"""Normalizing names, titles and locations for dedupe (DISC-5), and HTML to text."""

import hashlib
import html
import re
import unicodedata

from bs4 import BeautifulSoup

_LEGAL = {
    "pvt", "private", "ltd", "limited", "llp", "llc", "inc", "incorporated", "corp",
    "corporation", "co", "company", "gmbh", "plc", "sa", "ag", "bv", "pte", "pty",
}  # fmt: skip
# Words companies often add to their name: "Paytrail Technologies" is Paytrail.
_GENERIC_TAIL = {
    "technologies", "technology", "tech", "solutions", "software", "systems", "services",
    "india", "global", "consulting", "infotech", "digital",
}  # fmt: skip
_CITY_ALIASES = {
    "bangalore": "bengaluru",
    "gurgaon": "gurugram",
    "bombay": "mumbai",
    "madras": "chennai",
    "calcutta": "kolkata",
    "new delhi": "delhi",
    "trivandrum": "thiruvananthapuram",
    "cochin": "kochi",
}
_TITLE_ALIASES = {
    "sr": "senior",
    "snr": "senior",
    "jr": "junior",
    "engg": "engineer",
    "eng": "engineer",
    "dev": "developer",
    "swe": "software engineer",
    "sde": "software development engineer",
    "mgr": "manager",
}
_REMOTE_WORDS = ("remote", "work from home", "wfh", "anywhere")


def fold(text: str) -> str:
    """Lowercase ASCII words only."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def normalize_company(name: str) -> str:
    words = fold(name.replace("&", " and ")).split()
    while len(words) > 1 and (words[-1] in _LEGAL or words[-1] in _GENERIC_TAIL):
        words.pop()
    return " ".join(words)


def normalize_title(title: str) -> str:
    # Drop bracketed notes such as "(Remote)" or "[Hiring]", and anything after " | ".
    title = re.sub(r"[\(\[].*?[\)\]]", " ", title or "")
    title = re.split(r"\s[|]\s", title)[0]
    words = []
    for w in fold(title).split():
        words.extend(_TITLE_ALIASES.get(w, w).split())
    return " ".join(words)


def normalize_location(location: str) -> str:
    """The first place named, as a canonical city; 'remote' for remote-only jobs."""
    text = fold(location)
    if not text:
        return ""
    if any(w in text for w in _REMOTE_WORDS) and len(text.split()) <= 3:
        return "remote"
    first = re.split(r"[,;/|]| or | and |·", (location or "").lower())[0]
    first = fold(first)
    for alias, city in _CITY_ALIASES.items():
        if first == alias or first.startswith(alias + " "):
            return city
    return first


def dedupe_key(company: str, title: str, location: str) -> str:
    return f"{normalize_company(company)}|{normalize_title(title)}|{normalize_location(location)}"


def work_mode_from(*texts: str) -> str | None:
    text = " ".join(fold(t) for t in texts if t)
    if "hybrid" in text:
        return "hybrid"
    if any(w in text for w in _REMOTE_WORDS):
        return "remote"
    if "on site" in text or "onsite" in text or "in office" in text:
        return "onsite"
    return None


def html_to_text(markup: str) -> str:
    """Readable text from an HTML fragment, keeping paragraph and list breaks."""
    if not markup:
        return ""
    if "<" not in markup and "&lt;" in markup:
        markup = html.unescape(markup)  # Greenhouse sends escaped HTML
    soup = BeautifulSoup(markup, "html.parser")
    for tag in soup(["script", "style", "head", "title"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for li in soup.find_all("li"):
        li.insert_before("\n- ")
    for block in soup.find_all(["p", "div", "h1", "h2", "h3", "h4", "h5", "tr", "ul", "ol"]):
        block.insert_after("\n")
    text = soup.get_text()
    lines = [re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def content_hash(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(p or "" for p in parts).encode()).hexdigest()


def clip(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"
