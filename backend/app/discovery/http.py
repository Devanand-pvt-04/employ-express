"""Polite HTTP for discovery: a descriptive User-Agent, short timeouts and robots.txt checks."""

import logging
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

log = logging.getLogger("employexpress.discovery")

USER_AGENT = (
    "EmployExpress/0.3 (personal job-search assistant; reads public job boards at most once a day)"
)
ROBOTS_AGENT = "EmployExpress"


def make_client(timeout: float = 20.0) -> httpx.Client:
    return httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/html;q=0.9"},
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
