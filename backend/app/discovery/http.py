"""Polite HTTP for discovery: a descriptive User-Agent, short timeouts and robots.txt checks."""

import logging
import re
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

log = logging.getLogger("employexpress.discovery")

USER_AGENT = (
    "EmployExpress/0.3 (personal job-search assistant; reads public job boards at most once a day)"
)
ROBOTS_AGENT = "EmployExpress"

# Sites that police bots. The app never requests their pages, not even through a redirect from
# a job-search site's link.
NEVER_FETCH = ("linkedin.com", "naukri.com", "indeed.com", "indeed.co.in")


def never_fetch(url: str) -> bool:
    host = re.sub(r"^https?://", "", url or "").split("/")[0].split(":")[0].lower()
    return any(host == d or host.endswith("." + d) for d in NEVER_FETCH)


class Refused(httpx.RequestError):
    """A request to a site the app never reads."""


def _guard(request: httpx.Request) -> None:
    if never_fetch(str(request.url)):
        raise Refused(f"{request.url.host} is never read by the app", request=request)


def make_client(timeout: float = 20.0) -> httpx.Client:
    return httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/html;q=0.9"},
        event_hooks={"request": [_guard]},
    )


class Robots:
    """Caches robots.txt per host for one run. A host whose robots.txt can't be read is allowed,
    as the robots.txt convention says, except when it answers 401/403 (then nothing is)."""

    def __init__(self, client: httpx.Client):
        self.client = client
        self._cache: dict[str, RobotFileParser | bool] = {}

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        host = f"{parts.scheme}://{parts.netloc}"
        if host not in self._cache:
            self._cache[host] = self._load(host)
        rules = self._cache[host]
        if isinstance(rules, bool):
            return rules
        return rules.can_fetch(ROBOTS_AGENT, url)

    def _load(self, host: str) -> RobotFileParser | bool:
        try:
            resp = self.client.get(f"{host}/robots.txt")
        except httpx.HTTPError:
            return True
        if resp.status_code in (401, 403):
            return False
        if resp.status_code >= 400:
            return True
        rp = RobotFileParser()
        rp.parse(resp.text.splitlines())
        return rp
