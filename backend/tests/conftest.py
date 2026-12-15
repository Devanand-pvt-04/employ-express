import os

from cryptography.fernet import Fernet

os.environ.setdefault("EE_DATABASE_URL", "sqlite:///:memory:")
os.environ["EE_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
os.environ["EE_SESSION_SECRET"] = "test-secret"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import Base, get_db, make_engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture
def db_session_factory(tmp_path):
    if os.environ.get("EE_TEST_LIBSQL"):
        # CI runs the suite a second time through the Turso (libsql) driver.
        engine = make_engine(f"sqlite+libsql:///{tmp_path / 'test.db'}")
    else:
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def settings():
    s = get_settings().model_copy()
    yield s


@pytest.fixture
def client(db_session_factory, settings):
    def _db():
        db = db_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def register(client, email="deva@example.com", password="correct-horse"):
    r = client.post("/api/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def authed(client):
    register(client)
    return client
