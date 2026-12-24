import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings
from app.routers import (
    auth,
    coach,
    discovery,
    home,
    jobs,
    matching,
    preferences,
    profile,
    setup,
    tailor,
    telegram,
    tracker,
)

log = logging.getLogger("employexpress")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    if settings.session_secret == "dev-only-change-me":
        log.warning("EE_SESSION_SECRET is the dev default. Set it in .env before real use.")
    if not settings.encryption_key:
        log.warning("EE_ENCRYPTION_KEY is not set; saving app passwords and tokens will fail.")
    if not settings.cron_secret:
        log.warning("EE_CRON_SECRET is not set; scheduled jobs (backups) will be refused.")
    yield


app = FastAPI(title="EmployExpress", version="0.1.0", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(preferences.router)
app.include_router(setup.router)
app.include_router(jobs.router)
app.include_router(profile.router)
app.include_router(discovery.router)
app.include_router(matching.router)
app.include_router(tailor.router)
app.include_router(coach.router)
app.include_router(tracker.router)
app.include_router(home.router)
app.include_router(telegram.router)


@app.get("/api/health")
def health():
    return {"status": "ok"}
