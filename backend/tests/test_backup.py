import gzip
import json

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import backup
from app.config import Settings
from app.db import make_engine
from app.models import Fact, Preference, User


def migrated_engine(path, driver="sqlite"):
    url = f"{driver}:///{path}"
    cfg = Config("alembic.ini")
    cfg.attributes["engine"] = engine = make_engine(url)
    command.upgrade(cfg, "head")
    return engine


@pytest.mark.parametrize("driver", ["sqlite", "sqlite+libsql"])
def test_dump_restores_into_empty_database(tmp_path, driver):
    src = migrated_engine(tmp_path / "src.db", driver)
    with Session(src) as db:
        user = User(email="deva@example.com", password_hash="x")
        user.preference = Preference(stacks=["Python", "React"], exp_min=0.5)
        db.add(user)
        db.flush()
        role = Fact(user_id=user.id, kind="role", title="SDE", org="Acme")
        db.add(role)
        db.flush()
        db.add(Fact(user_id=user.id, parent_id=role.id, kind="achievement", text="Cut p95 40%"))
        db.commit()

    path = backup.dump(src, tmp_path / "b.json.gz")
    doc = json.loads(gzip.decompress(path.read_bytes()))
    assert doc["tables"]["users"][0]["email"] == "deva@example.com"

    dst = migrated_engine(tmp_path / "dst.db", driver)
    assert backup.restore(dst, path) == 4
    with Session(dst) as db:
        user = db.scalar(select(User))
        assert user.email == "deva@example.com"
        assert user.preference.stacks == ["Python", "React"]
        assert user.created_at is not None
        child = db.scalar(select(Fact).where(Fact.parent_id.is_not(None)))
        assert child.text == "Cut p95 40%"

    with pytest.raises(ValueError, match="already has users"):
        backup.restore(dst, path)


def test_backup_skipped_without_storage():
    assert backup.run(Settings())["status"] == "skipped"
    assert backup.upload(None, Settings()) is False
