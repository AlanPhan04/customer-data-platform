"""Purpose-built web SQL editor for this stack.

Not a generic multi-database tool: it knows exactly three backends -
Flink's SQL Gateway (REST, session-based), ClickHouse (HTTP interface) and
Spark SQL (Spark Thrift Server). For Spark, an "Optimize" toggle sends the query
through the Nala (SparkSQL optimizer) service before it is submitted (see optimizer.py).
Built instead of wiring a generic client (Hue, CloudBeaver, ...) because those
either don't support Flink at all (Zeppelin: version wall) or need a from-source
rebuild to add a new custom driver (CloudBeaver CE - verified via its GraphQL API,
no driver-creation mutation exists). Covering both backends here made a
separate tool for ClickHouse alone redundant, so there's just this one editor.
"""
import os
import time

import requests
from flask import Flask, jsonify, request, send_from_directory

import auth
import optimizer
import spark_backend

app = Flask(__name__, static_folder="static")
app.before_request(auth.require_auth)

FLINK_GATEWAY_URL = os.environ.get("FLINK_GATEWAY_URL", "http://sql-gateway:8083")
CLICKHOUSE_URL = os.environ.get("CLICKHOUSE_URL", "http://clickhouse:8123")
CLICKHOUSE_USER = os.environ.get("CLICKHOUSE_USER", "default")
CLICKHOUSE_PASSWORD = os.environ.get("CLICKHOUSE_PASSWORD", "clickhouse")

# One long-lived Flink session so CREATE TABLE statements stay visible to
# later queries in the same browser tab - a fresh session per query would
# lose everything, since Flink's default catalog is in-memory per session.
_flink_session_handle = None

_CREATE_HIVE_CATALOG_SQL = (
    "CREATE CATALOG IF NOT EXISTS hive_catalog WITH "
    "('type'='hive','default-database'='default','hive-conf-dir'='/opt/hive/conf')"
)


def _open_flink_session():
    resp = requests.post(f"{FLINK_GATEWAY_URL}/v1/sessions", json={}, timeout=10)
    resp.raise_for_status()
    return resp.json()["sessionHandle"]


def _get_flink_session():
    global _flink_session_handle
    if _flink_session_handle is None:
        _flink_session_handle = _open_flink_session()
        # So sidebar-generated queries against hive_catalog tables (already persisted
        # in the metastore from the pipeline bootstrap) work immediately, without the
        # user having to type this boilerplate first.
        _execute_flink_statement(_flink_session_handle, _CREATE_HIVE_CATALOG_SQL, timeout=20)
    return _flink_session_handle


def _execute_flink_statement(session, sql, timeout=30):
    """Submit one statement, wait for it to finish, return (status, operation)."""
    resp = requests.post(
        f"{FLINK_GATEWAY_URL}/v1/sessions/{session}/statements",
        json={"statement": sql},
        timeout=10,
    )
    resp.raise_for_status()
    operation = resp.json()["operationHandle"]

    deadline = time.time() + timeout
    status = None
    while time.time() < deadline:
        status_resp = requests.get(
            f"{FLINK_GATEWAY_URL}/v1/sessions/{session}/operations/{operation}/status",
            timeout=10,
        )
        status_resp.raise_for_status()
        status = status_resp.json()["status"]
        if status in ("FINISHED", "ERROR", "CANCELED"):
            break
        time.sleep(0.5)
    return status, operation


def _flink_error_detail(session, operation):
    # ERROR operations carry their exception in the result/0 payload, but as a full
    # Java stack trace - the first line is just "<Exception on server side:", not
    # useful. The real message is on the deepest "Caused by:" line.
    try:
        err_resp = requests.get(
            f"{FLINK_GATEWAY_URL}/v1/sessions/{session}/operations/{operation}/result/0",
            timeout=10,
        )
        errors = err_resp.json().get("errors", [])
        if errors:
            trace = errors[-1]
            caused_by = [line.strip() for line in trace.splitlines() if line.strip().startswith("Caused by:")]
            return caused_by[-1] if caused_by else trace.splitlines()[1].strip()
    except (requests.RequestException, ValueError, IndexError):
        pass
    return None


def _fetch_flink_rows(session, operation, max_rows=500, timeout=20):
    # FINISHED just means the query was accepted and is producing a result stream -
    # actual rows arrive by walking nextResultUri, and early pages are often empty
    # while the job is still starting up. Keep following it until either some rows
    # show up, the stream ends (no more nextResultUri), or we've waited long enough.
    columns = None
    rows = []
    next_path = f"/v1/sessions/{session}/operations/{operation}/result/0?rowFormat=JSON"
    deadline = time.time() + timeout
    while next_path and time.time() < deadline and len(rows) < max_rows:
        page_resp = requests.get(f"{FLINK_GATEWAY_URL}{next_path}", timeout=10)
        page_resp.raise_for_status()
        payload = page_resp.json()
        results = payload.get("results", {})
        if columns is None and results.get("columns"):
            columns = [c["name"] for c in results["columns"]]
        rows.extend(r["fields"] for r in results.get("data", []))
        next_path = payload.get("nextResultUri")
        if next_path and not rows:
            time.sleep(0.5)
        elif next_path and rows:
            break  # got a batch - good enough for a query editor preview
    return columns or [], rows


def _run_flink_query(sql):
    session = _get_flink_session()
    try:
        status, operation = _execute_flink_statement(session, sql)
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            # Session expired/closed on the gateway side - open a fresh one and retry once.
            global _flink_session_handle
            _flink_session_handle = None
            session = _get_flink_session()
            status, operation = _execute_flink_statement(session, sql)
        else:
            raise

    if status != "FINISHED":
        detail = _flink_error_detail(session, operation)
        base = f"Query {status.lower() if status else 'timed out'}."
        return {"error": f"{base} {detail}" if detail else base}

    columns, rows = _fetch_flink_rows(session, operation)
    return {"columns": columns, "rows": rows}


def _run_clickhouse_query(sql):
    stripped = sql.strip().rstrip(";")
    is_select_like = stripped[:6].upper() in ("SELECT", "SHOW T", "DESCRI", "EXPLAI")
    query = f"{stripped} FORMAT JSON" if is_select_like else stripped

    resp = requests.post(
        CLICKHOUSE_URL,
        params={"user": CLICKHOUSE_USER, "password": CLICKHOUSE_PASSWORD},
        data=query.encode("utf-8"),
        timeout=30,
    )
    if not resp.ok:
        return {"error": resp.text}

    if not is_select_like:
        return {"columns": ["status"], "rows": [["OK"]]}

    data = resp.json()
    columns = [c["name"] for c in data.get("meta", [])]
    rows = [[row.get(c) for c in columns] for row in data.get("data", [])]
    return {"columns": columns, "rows": rows}


def _get_clickhouse_schema():
    resp = requests.post(
        CLICKHOUSE_URL,
        params={"user": CLICKHOUSE_USER, "password": CLICKHOUSE_PASSWORD},
        data=(
            "SELECT database, table, name, type FROM system.columns "
            "WHERE database NOT IN ('system','information_schema','INFORMATION_SCHEMA') "
            "ORDER BY database, table, position FORMAT JSON"
        ),
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json().get("data", [])

    databases = {}
    for row in data:
        db = databases.setdefault(row["database"], {})
        tbl = db.setdefault(row["table"], [])
        tbl.append({"name": row["name"], "type": row["type"]})

    return [
        {
            "name": db_name,
            "tables": [{"name": t, "columns": cols} for t, cols in tables.items()],
        }
        for db_name, tables in databases.items()
    ]


def _q(identifier):
    """Backtick-quote a Flink SQL identifier - needed because names like the Hive
    catalog's "default" database collide with reserved keywords otherwise."""
    return f"`{identifier}`"


def _get_flink_schema():
    """Schema tree for the browser sidebar - uses its own throwaway session so it
    never disturbs the user's persistent editor session (e.g. its current catalog)."""
    session = _open_flink_session()
    try:
        _execute_flink_statement(session, _CREATE_HIVE_CATALOG_SQL, timeout=20)

        catalogs_tree = []
        status, op = _execute_flink_statement(session, "SHOW CATALOGS")
        catalogs = [r[0] for r in _fetch_flink_rows(session, op)[1]] if status == "FINISHED" else []

        for catalog in catalogs:
            status, op = _execute_flink_statement(session, f"SHOW DATABASES FROM {_q(catalog)}")
            databases = [r[0] for r in _fetch_flink_rows(session, op)[1]] if status == "FINISHED" else []
            # SHOW TABLES FROM only accepts a single identifier (the immediate parent),
            # not a dotted catalog.database path - switch catalog context first instead.
            _execute_flink_statement(session, f"USE CATALOG {_q(catalog)}")
            db_nodes = []
            for db in databases:
                status, op = _execute_flink_statement(session, f"SHOW TABLES FROM {_q(db)}")
                tables = [r[0] for r in _fetch_flink_rows(session, op)[1]] if status == "FINISHED" else []
                table_nodes = []
                for table in tables:
                    status, op = _execute_flink_statement(
                        session, f"DESCRIBE {_q(catalog)}.{_q(db)}.{_q(table)}"
                    )
                    if status == "FINISHED":
                        cols, rows = _fetch_flink_rows(session, op)
                        name_idx = cols.index("name") if "name" in cols else 0
                        type_idx = cols.index("type") if "type" in cols else 1
                        columns = [{"name": r[name_idx], "type": r[type_idx]} for r in rows]
                    else:
                        columns = []
                    table_nodes.append({"name": table, "columns": columns})
                db_nodes.append({"name": db, "tables": table_nodes})
            catalogs_tree.append({"name": catalog, "databases": db_nodes})

        return catalogs_tree
    finally:
        try:
            requests.delete(f"{FLINK_GATEWAY_URL}/v1/sessions/{session}", timeout=5)
        except requests.RequestException:
            pass


def _run_spark_query(sql, optimize):
    user = auth.current_user()
    if not optimize:  # toggle OFF: exactly the statement the user typed
        try:
            return spark_backend.run_query(sql, user)
        except spark_backend.SparkError as exc:
            return {"error": str(exc)}

    to_run, info = optimizer.plan(sql.rstrip().rstrip(";"), user)
    try:
        result = spark_backend.run_query(optimizer.tag(to_run, info["query_id"]), user)
    except spark_backend.SparkError as exc:
        result = {"error": str(exc)}
    optimizer.request_runtime_analysis(info)
    result["optimization"] = info
    return result


@app.route("/api/me")
def me():
    return jsonify({"user": auth.current_user(), "optimizer": optimizer.enabled()})


@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/api/query", methods=["POST"])
def query():
    body = request.get_json(force=True)
    backend = body.get("backend")
    sql = (body.get("sql") or "").strip()
    if not sql:
        return jsonify({"error": "Enter a SQL statement first."}), 400

    try:
        if backend == "flink":
            result = _run_flink_query(sql)
        elif backend == "clickhouse":
            result = _run_clickhouse_query(sql)
        elif backend == "spark":
            result = _run_spark_query(sql, optimize=bool(body.get("optimize")))
        else:
            return jsonify({"error": f"Unknown backend '{backend}'"}), 400
    except requests.RequestException as exc:
        return jsonify({"error": f"Could not reach {backend}: {exc}"}), 502
    except ConnectionError as exc:
        return jsonify({"error": str(exc)}), 502

    status_code = 400 if "error" in result else 200
    return jsonify(result), status_code


@app.route("/api/schema", methods=["GET"])
def schema():
    backend = request.args.get("backend")
    try:
        if backend == "flink":
            return jsonify({"catalogs": _get_flink_schema()})
        elif backend == "clickhouse":
            return jsonify({"databases": _get_clickhouse_schema()})
        elif backend == "spark":
            return jsonify({"databases": spark_backend.get_schema(auth.current_user())})
        return jsonify({"error": f"Unknown backend '{backend}'"}), 400
    except requests.RequestException as exc:
        return jsonify({"error": f"Could not reach {backend}: {exc}"}), 502
    except Exception as exc:  # noqa: BLE001 - PyHive/thrift errors for the spark schema browser
        return jsonify({"error": f"Could not load {backend} schema: {type(exc).__name__}"}), 502


@app.route("/api/flink/reset-session", methods=["POST"])
def reset_flink_session():
    global _flink_session_handle
    _flink_session_handle = None
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8090, threaded=True)
