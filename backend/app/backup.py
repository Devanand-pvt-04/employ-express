"""Nightly backup of the whole database to S3-compatible object storage.

Turso's free plan keeps only 1 day of point-in-time restore, so the nightly job also writes a
logical dump (every table, as gzipped JSON) to object storage such as Cloudflare R2's free 10 GB.
A dump works the same for a Turso database and a local SQLite file.

By hand:
    python -m app.backup dump backup.json.gz       write a dump of EE_DATABASE_URL
    python -m app.backup restore backup.json.gz    load a dump into an empty, migrated database
"""

import base64
import gzip
import json
import logging
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine, func, select, text

import app.models  # noqa: F401  (registers tables on Base.metadata)
from app.config import Settings, get_settings
from app.db import Base

log = logging.getLogger("employexpress.backup")

FORMAT = 1


def _encode(value):
    if isinstance(value, bytes | bytearray | memoryview):
        return {"$b64": base64.b64encode(bytes(value)).decode()}
    return value


def _decode(value):
    if isinstance(value, dict) and set(value) == {"$b64"}:
        return base64.b64decode(value["$b64"])
    return value


def dump(engine: Engine, path: Path, now: datetime | None = None) -> Path:
    """Write every application table, plus the migration version, to a gzipped JSON file."""
    tables: dict[str, list[dict]] = {}
    with engine.connect() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        for table in Base.metadata.sorted_tables:
            # Raw column values, so the dump round-trips exactly whatever SQLite stored. Rows go
            # in key order so a fact's parent (always created first) is restored before it.
            order = ", ".join(f'"{c.name}"' for c in table.primary_key.columns) or "rowid"
            rows = conn.execute(text(f'SELECT * FROM "{table.name}" ORDER BY {order}')).mappings()
            tables[table.name] = [{k: _encode(v) for k, v in row.items()} for row in rows]
    doc = {
        "format": FORMAT,
        "created_at": (now or datetime.now(UTC)).isoformat(),
        "alembic_version": version,
        "tables": tables,
    }
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(doc, f)
    return path


def restore(engine: Engine, path: Path) -> int:
    """Load a dump into a database that is migrated to the same version and still empty."""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        doc = json.load(f)
    if doc.get("format") != FORMAT:
        raise ValueError(f"Unknown backup format {doc.get('format')!r}")
    count = 0
    with engine.begin() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        if version != doc["alembic_version"]:
            raise ValueError(
                f"Backup is from migration {doc['alembic_version']}, database is at {version}. "
                "Run `alembic upgrade <that version>` on an empty database first."
            )
        users = Base.metadata.tables["users"]
        if conn.execute(select(func.count()).select_from(users)).scalar():
            raise ValueError("The database already has users; restore only into an empty one.")
        for table in Base.metadata.sorted_tables:
            rows = doc["tables"].get(table.name, [])
            if not rows:
                continue
            cols = list(rows[0])
            names = ", ".join(f'"{c}"' for c in cols)
            params = ", ".join(f":{c}" for c in cols)
            sql = text(f'INSERT INTO "{table.name}" ({names}) VALUES ({params})')
            conn.execute(sql, [{k: _decode(v) for k, v in row.items()} for row in rows])
            count += len(rows)
    return count


def upload(path: Path, settings: Settings) -> bool:
    """Copy a dump to object storage. Returns False when storage isn't configured."""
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


def run(settings: Settings | None = None, engine: Engine | None = None) -> dict:
    """The nightly job: dump to a temp file and upload it. Skipped without storage."""
    settings = settings or get_settings()
    if not (settings.backup_s3_endpoint and settings.backup_s3_bucket):
        log.warning("Backup skipped: EE_BACKUP_S3_ENDPOINT and EE_BACKUP_S3_BUCKET are not set.")
        return {"status": "skipped", "reason": "backup storage not configured"}
    if engine is None:
        from app.db import engine
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    with tempfile.TemporaryDirectory() as tmp:
        path = dump(engine, Path(tmp) / f"employexpress-{stamp}.json.gz")
        upload(path, settings)
    log.info("Backup %s uploaded", path.name)
    return {"status": "ok", "file": f"backups/{path.name}"}


def main(argv: list[str]) -> None:
    logging.basicConfig(level=logging.INFO)
    from app.db import engine

    if len(argv) == 2 and argv[0] == "dump":
        print(dump(engine, Path(argv[1])))
    elif len(argv) == 2 and argv[0] == "restore":
        print(f"Restored {restore(engine, Path(argv[1]))} rows")
    else:
        sys.exit("usage: python -m app.backup dump|restore <file.json.gz>")


if __name__ == "__main__":
    main(sys.argv[1:])
