"""Spark SQL backend: Spark Thrift Server (HiveServer2 protocol) through PyHive.

One short-lived connection per request keeps this thread-safe under Flask's threaded
server; Spark Thrift Server sessions are cheap. The editor user name (from Basic auth)
is passed as the session user so Spark's own UI/logs show who ran what.
"""
import os

from pyhive import hive

SPARK_THRIFT_HOST = os.environ.get("SPARK_THRIFT_HOST", "spark-thrift")
SPARK_THRIFT_PORT = int(os.environ.get("SPARK_THRIFT_PORT", "10000"))
SPARK_THRIFT_AUTH = os.environ.get("SPARK_THRIFT_AUTH", "NONE")
SPARK_THRIFT_PASSWORD = os.environ.get("SPARK_THRIFT_PASSWORD") or None
MAX_ROWS = int(os.environ.get("SPARK_MAX_ROWS", "500"))


class SparkError(Exception):
    """Query failed on Spark - message is safe to show to the user."""


def _connect(user):
    kwargs = {"host": SPARK_THRIFT_HOST, "port": SPARK_THRIFT_PORT, "username": user or "editor", "auth": SPARK_THRIFT_AUTH}
    if SPARK_THRIFT_AUTH in ("LDAP", "CUSTOM"):
        kwargs["password"] = SPARK_THRIFT_PASSWORD
    return hive.connect(**kwargs)


def _message(exc):
    # PyHive wraps the server error in a thrift struct; errorMessage holds the useful part.
    status = getattr(getattr(exc, "args", [None])[0], "status", None)
    msg = getattr(status, "errorMessage", None) or str(exc)
    return msg.strip().splitlines()[0][:2000] if msg else type(exc).__name__


def run_query(sql, user=None):
    try:
        conn = _connect(user)
    except Exception as exc:  # noqa: BLE001 - connection problems become a 502 upstream
        raise ConnectionError(f"Could not reach Spark Thrift Server at {SPARK_THRIFT_HOST}:{SPARK_THRIFT_PORT}") from exc
    try:
        cur = conn.cursor()
        try:
            cur.execute(sql)
        except Exception as exc:  # noqa: BLE001
            raise SparkError(_message(exc)) from None
        if not cur.description:
            return {"columns": ["status"], "rows": [["OK"]]}
        columns = [d[0].split(".")[-1] for d in cur.description]
        rows = [list(r) for r in cur.fetchmany(MAX_ROWS)]
        return {"columns": columns, "rows": [[_jsonable(v) for v in r] for r in rows]}
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def _jsonable(v):
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


def get_schema(user=None, max_tables=200):
    """Same shape as the ClickHouse schema: [{name, tables: [{name, columns: [{name, type}]}]}]."""
    conn = _connect(user)
    try:
        cur = conn.cursor()
        cur.execute("SHOW DATABASES")
        databases = [r[0] for r in cur.fetchall()]
        out, seen = [], 0
        for db in databases:
            cur.execute(f"SHOW TABLES IN `{db.replace('`', '``')}`")
            tables = []
            for row in cur.fetchall():
                name, is_temp = row[1], bool(row[2]) if len(row) > 2 else False
                if is_temp or seen >= max_tables:
                    continue
                seen += 1
                cur.execute(f"DESCRIBE `{db.replace('`', '``')}`.`{name.replace('`', '``')}`")
                cols = []
                for col_name, col_type, *_ in cur.fetchall():
                    if not col_name or col_name.startswith("#"):
                        break  # partition section repeats the columns
                    cols.append({"name": col_name, "type": col_type})
                tables.append({"name": name, "columns": cols})
            out.append({"name": db, "tables": tables})
        return out
    finally:
        conn.close()
