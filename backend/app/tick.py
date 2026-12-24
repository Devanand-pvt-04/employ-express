"""The hourly `tick` job: discovery, then tracking, then matching, then any digests that are
due and alerts for strong new matches.

Cloud Scheduler calls POST /api/jobs/tick at five past every hour. Discovery works within its
own time budget (EE_DISCOVERY_BUDGET_SECONDS), matching within EE_MATCH_BUDGET_SECONDS, and the
digests always get their turn, so the whole run stays under the 900 s request timeout.
"""

import logging

from app.config import get_settings
from app.discovery import run as discovery
from app.matching import digest, instant
from app.matching import run as matching
from app.tracking import run as tracking

log = logging.getLogger("employexpress.tick")


def tick(api_url: str | None = None) -> dict:
    """One hourly run. `api_url` is this API's public address, for Telegram's buttons."""
    from app.db import SessionLocal

    settings = get_settings()
    result = discovery.tick()
    errors = list(result.pop("errors", []))
    with SessionLocal() as db:
        # Emails about applications were read with the inbox; now ghosting and instant
        # alerts for interview invites and offers (NOT-3), before the slower matching.
        t = tracking.tick(db, settings)
        result.update(ghosted=t.get("ghosted", 0), instant_alerts=len(t.get("alerts") or {}))
        if "error" in t:
            errors.append(t["error"])
        try:
            m = matching.run(db, settings, settings.match_budget_seconds)
            result.update(scored=m["scored"], ai_read=m["ai_read"])
            errors += m["errors"]
        except Exception as exc:  # noqa: BLE001  digests still go out
            db.rollback()
            log.exception("Matching failed")
            errors.append(f"matching: {exc}")
        try:
            sent = digest.run_all(db, settings)
            result["digests"] = {
                str(uid): f"{r['jobs']} jobs" if r["ok"] else r["message"]
                for uid, r in sent.items()
            }
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log.exception("Digests failed")
            errors.append(f"digest: {exc}")
        # After the digest, so a job in today's digest isn't also sent on its own.
        try:
            result["match_alerts"] = sum(instant.run_all(db, settings, api_url).values())
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log.exception("Match alerts failed")
            errors.append(f"match alerts: {exc}")
    result["errors"] = errors[:10]
    return result
