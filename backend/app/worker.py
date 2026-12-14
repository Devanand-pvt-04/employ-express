"""Background worker: runs the daily jobs on the server, so nothing runs on a laptop.

Today it runs the nightly backup. Job polling and the daily digests (milestones 3
and 4) will be added to JOBS. Start it with:  python -m app.worker
"""

import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app import backup
from app.config import get_settings

log = logging.getLogger("employexpress.worker")


def next_run(now: datetime, hour: int) -> datetime:
    """The next time the clock reads `hour`:00 in now's timezone."""
    target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    return target if target > now else target + timedelta(days=1)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    settings = get_settings()
    tz = ZoneInfo(settings.timezone)
    jobs: list[tuple[str, int, Callable[[], object]]] = [
        ("backup", settings.backup_hour, backup.run),
    ]
    due = {name: next_run(datetime.now(tz), hour) for name, hour, _ in jobs}
    for name, when in due.items():
        log.info("%s scheduled for %s", name, when.isoformat())
    while True:
        now = datetime.now(tz)
        for name, hour, fn in jobs:
            if now >= due[name]:
                try:
                    fn()
                except Exception:  # keep the worker alive; the next run may succeed
                    log.exception("%s failed", name)
                due[name] = next_run(now, hour)
                log.info("%s next at %s", name, due[name].isoformat())
        time.sleep(30)


if __name__ == "__main__":
    main()
