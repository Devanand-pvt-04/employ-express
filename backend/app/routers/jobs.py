import hmac
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.concurrency import run_in_threadpool

from app import jobs
from app.config import Settings, get_settings

router = APIRouter(prefix="/api/jobs", tags=["jobs"])
log = logging.getLogger("employexpress.jobs")


@router.post("/{name}")
async def run_job(
    name: str,
    x_ee_cron_secret: str = Header(default=""),
    settings: Settings = Depends(get_settings),
):
    if not settings.cron_secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "EE_CRON_SECRET is not set")
    if not hmac.compare_digest(x_ee_cron_secret.encode(), settings.cron_secret.encode()):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bad cron secret")
    job = jobs.JOBS.get(name)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No job named {name!r}")
    log.info("Running job %s", name)
    # A failure returns 500, so Cloud Scheduler marks the run failed and retries it.
    return {"job": name, **(await run_in_threadpool(job))}
