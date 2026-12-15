from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

import app.libsql_dialect  # noqa: F401  (registers the sqlite+libsql dialect)
from app.config import get_settings


class Base(DeclarativeBase):
    pass


def normalize_url(url: str) -> str:
    """Accept Turso's `libsql://host` URL as shown in its dashboard and CLI."""
    if url.startswith("libsql://"):
        return "sqlite+libsql://" + url.removeprefix("libsql://")
    return url


def make_engine(url: str, auth_token: str = "") -> Engine:
    url = normalize_url(url)
    parsed = make_url(url)
    is_turso = parsed.drivername == "sqlite+libsql" and bool(parsed.host)
    is_local_file = parsed.get_backend_name() == "sqlite" and parsed.database not in (
        None,
        "",
        ":memory:",
    )
    if is_local_file and not is_turso:
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)

    if is_turso:
        # Each request opens a short HTTP stream to Turso; pre_ping recovers from ones that
        # expired while the Cloud Run instance sat idle.
        engine = create_engine(url, connect_args={"auth_token": auth_token}, pool_pre_ping=True)
    elif parsed.drivername == "sqlite+libsql":
        engine = create_engine(url)  # libsql connections may be shared across threads
    else:
        engine = create_engine(url, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - trivial
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        if is_local_file and not is_turso:
            cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

    return engine


_settings = get_settings()
engine = make_engine(_settings.database_url, _settings.database_auth_token)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
