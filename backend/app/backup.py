"""Nightly SQLite backup.

Takes a consistent snapshot with SQLite's online backup API (safe while the app is
running), gzips it into <data dir>/backups, keeps the newest few, and uploads it to
S3-compatible object storage (Oracle Object Storage's free 20 GB) when configured.

Run once by hand with:  python -m app.backup
"""

import gzip
import logging
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from app.config import Settings, get_settings

log = logging.getLogger("employexpress.backup")


def _db_path(settings: Settings) -> Path:
    url = settings.database_url
    if not url.startswith("sqlite:///") or url.startswith("sqlite:///:memory:"):
        raise ValueError(f"Backups only support a SQLite file, not {url}")
    return Path(url.removeprefix("sqlite:///"))


def snapshot(settings: Settings, now: datetime | None = None) -> Path:
    """Write a gzipped snapshot and prune old local copies. Returns the new file."""
    db_file = _db_path(settings)
    out_dir = db_file.parent / "backups"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    raw = out_dir / f"employexpress-{stamp}.db"
    src = sqlite3.connect(db_file)
    dst = sqlite3.connect(raw)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    gz = raw.with_suffix(".db.gz")
    with raw.open("rb") as f_in, gzip.open(gz, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)
    raw.unlink()
    for old in sorted(out_dir.glob("employexpress-*.db.gz"))[: -settings.backup_keep]:
        old.unlink()
    return gz


def upload(path: Path, settings: Settings) -> bool:
    """Copy a snapshot to object storage. Returns False when storage isn't configured."""
    if not (settings.backup_s3_endpoint and settings.backup_s3_bucket):
        return False
    import boto3  # imported lazily: only needed when uploads are on

    s3 = boto3.client(
        "s3",
        endpoint_url=settings.backup_s3_endpoint,
        region_name=settings.backup_s3_region or None,
        aws_access_key_id=settings.backup_s3_access_key,
        aws_secret_access_key=settings.backup_s3_secret_key,
    )
    s3.upload_file(str(path), settings.backup_s3_bucket, f"backups/{path.name}")
    return True


def run(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    path = snapshot(settings)
    uploaded = upload(path, settings)
    log.info("Backup written to %s%s", path, " and uploaded" if uploaded else "")
    return path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run()
