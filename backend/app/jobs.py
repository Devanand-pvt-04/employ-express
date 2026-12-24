"""Scheduled jobs, triggered over HTTP so they run on serverless hosting.

Cloud Scheduler calls POST /api/jobs/<name> with the X-EE-Cron-Secret header. Each job is a
plain function that takes the API's public address and returns a small JSON-able summary.

Cloud Scheduler's free tier has 3 jobs, so everything periodic goes through two of them:
`backup` nightly, and `tick` hourly, which reads alert emails, polls watched companies that are
due (each at most once a day), fetches job descriptions, scores new jobs and sends the daily
digests (see app/tick.py). It also tracks applications: replies in the job inbox, ghosting
and instant alerts for interview invites and offers.
"""

from collections.abc import Callable

from app import backup, tick

JOBS: dict[str, Callable[[str | None], dict]] = {
    "backup": lambda _api_url: backup.run(),
    "tick": tick.tick,
}
