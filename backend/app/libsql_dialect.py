"""SQLAlchemy dialect for Turso (libSQL), on Turso's maintained `libsql` package.

Turso's own `sqlalchemy-libsql` still depends on the retired `libsql-experimental` driver, so
this is the same thin layer over SQLAlchemy's pysqlite dialect, pointed at `libsql`. It is
registered as `sqlite+libsql`:

    sqlite+libsql://my-db-me.aws-ap-south-1.turso.io   remote Turso database (auth_token arg)
    sqlite+libsql:///path/to/file.db                   local file, used by the tests

app.db turns the `libsql://...` URL Turso shows you into the first form.
"""

from sqlalchemy.dialects import registry
from sqlalchemy.dialects.sqlite.pysqlite import SQLiteDialect_pysqlite


class SQLiteDialect_libsql(SQLiteDialect_pysqlite):  # noqa: N801  (SQLAlchemy naming)
    driver = "libsql"
    supports_statement_cache = True

    @classmethod
    def import_dbapi(cls):
        import libsql

        return libsql

    def on_connect(self):
        # pysqlite's hook registers a REGEXP function; libsql connections can't, and we don't
        # use it.
        return None

    def create_connect_args(self, url):
        if url.host:
            target = f"libsql://{url.host}" + (f":{url.port}" if url.port else "")
            return [target], {}
        return [url.database or ":memory:"], {}

    def is_disconnect(self, e, connection, cursor):
        # Remote streams expire after idling; let the pool replace the connection.
        msg = str(e).lower()
        if "stream" in msg and ("expired" in msg or "not found" in msg):
            return True
        return super().is_disconnect(e, connection, cursor)


registry.register("sqlite.libsql", __name__, "SQLiteDialect_libsql")
