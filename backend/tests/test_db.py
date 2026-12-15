from sqlalchemy.engine import make_url

from app.db import make_engine, normalize_url
from app.libsql_dialect import SQLiteDialect_libsql


def test_turso_url_from_dashboard_is_accepted():
    url = normalize_url("libsql://employexpress-deva.aws-ap-south-1.turso.io")
    assert url == "sqlite+libsql://employexpress-deva.aws-ap-south-1.turso.io"
    args, kwargs = SQLiteDialect_libsql().create_connect_args(make_url(url))
    assert args == ["libsql://employexpress-deva.aws-ap-south-1.turso.io"]


def test_remote_engine_passes_auth_token():
    engine = make_engine("libsql://db-org.turso.io", auth_token="tok")
    assert engine.dialect.driver == "libsql"
    # create_engine is lazy: no connection to Turso is made here.
    assert engine.pool._pre_ping


def test_plain_sqlite_urls_are_unchanged():
    assert normalize_url("sqlite:///./data/x.db") == "sqlite:///./data/x.db"
