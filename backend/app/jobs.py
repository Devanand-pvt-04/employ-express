"""Scheduled jobs, triggered over HTTP so they run on serverless hosting.

Cloud Scheduler calls POST /api/jobs/<name> with the X-EE-Cron-Secret header. Each job is a
plain function that returns a small JSON-able summary. Job polling and the daily digests
(milestones 3 and 4) get added to JOBS.
"""

from collections.abc import Callable

from app import backup

JOBS: dict[str, Callable[[], dict]] = {
    "backup": backup.run,
}
