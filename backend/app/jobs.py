"""Scheduled jobs, triggered over HTTP so they run on serverless hosting.

Cloud Scheduler calls POST /api/jobs/<name> with the X-EE-Cron-Secret header. Each job is a
plain function that returns a small JSON-able summary.

Cloud Scheduler's free tier has 3 jobs, so everything periodic goes through two of them:
`backup` nightly, and `tick` hourly, which reads alert emails, polls watched companies that are
due (each at most once a day) and fetches job descriptions. Milestone 4's digests join `tick`.
"""

from collections.abc import Callable

from app import backup
from app.discovery import run as discovery

JOBS: dict[str, Callable[[], dict]] = {
    "backup": backup.run,
    "tick": discovery.tick,
}
