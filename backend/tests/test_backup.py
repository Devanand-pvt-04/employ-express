import gzip
import sqlite3
from datetime import UTC, datetime

from app import backup
from app.config import Settings
from app.worker import next_run


def test_snapshot_is_readable_and_pruned(tmp_path):
    db = tmp_path / "employexpress.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE t (x)")
        conn.execute("INSERT INTO t VALUES (42)")
    settings = Settings(database_url=f"sqlite:///{db}", backup_keep=2)
    for day in (1, 2, 3):
        path = backup.snapshot(settings, datetime(2026, 11, day, tzinfo=UTC))
    kept = sorted(p.name for p in (tmp_path / "backups").iterdir())
    assert kept == ["employexpress-20261102T000000Z.db.gz", "employexpress-20261103T000000Z.db.gz"]
    restored = tmp_path / "restored.db"
    restored.write_bytes(gzip.decompress(path.read_bytes()))
    with sqlite3.connect(restored) as conn:
        assert conn.execute("SELECT x FROM t").fetchone() == (42,)


def test_upload_skipped_without_storage(tmp_path):
    assert backup.upload(tmp_path / "x.gz", Settings()) is False


def test_next_run_rolls_to_tomorrow():
    now = datetime(2026, 11, 27, 4, 0, tzinfo=UTC)
    assert next_run(now, 3) == datetime(2026, 11, 28, 3, 0, tzinfo=UTC)
    assert next_run(now, 5) == datetime(2026, 11, 27, 5, 0, tzinfo=UTC)
