"""Optimize-before-submit flow for the Spark backend, through the Nala service (SparkSQL optimizer).

    analyze (<= NALA_TIMEOUT_S) -> run rewrite only if the service says auto_apply,
    else the original -> tag the statement with /* nala:qid=<id> */ -> after Spark
    finishes, ask the service for a runtime analysis in the background.

Fail-open: if the optimizer is slow, down or returns garbage, the user's original SQL
runs exactly as typed (apart from the tag) and the editor shows why.
"""
import logging
import os
import threading
import uuid

import requests

log = logging.getLogger("query-editor.optimizer")

NALA_URL = os.environ.get("NALA_URL", "").rstrip("/")
NALA_TIMEOUT_S = float(os.environ.get("NALA_TIMEOUT_S", "2"))
SPARK_SESSION_TZ = os.environ.get("SPARK_SESSION_TZ", "UTC")
NALA_PUBLIC_URL = os.environ.get("NALA_PUBLIC_URL", "").rstrip("/")  # browser-facing base for report links

# The service rejects anything but one SELECT; skip the round trip for obvious non-queries.
_QUERY_PREFIXES = ("SELECT", "WITH", "(", "FROM", "VALUES", "TABLE")

_session = requests.Session()
_session.trust_env = False  # the optimizer is an in-cluster service; never route it through a proxy


def enabled():
    return bool(NALA_URL)


def qid_tag(query_id):
    return f"/* nala:qid={query_id} */"


def _summary_findings(findings):
    return [{k: f.get(k) for k in ("rule_id", "severity", "title", "suggestion", "auto_fixable", "location")}
            for f in findings]


def _report_url(query_id):
    base = NALA_PUBLIC_URL or NALA_URL
    return f"{base}/reports/{query_id}"


def plan(sql, user):
    """Decide what to send to Spark. Returns (sql_to_run, info dict for the UI)."""
    query_id = uuid.uuid4().hex
    info = {"query_id": query_id, "executed": "original", "original_sql": sql, "optimized_sql": None,
            "status": None, "findings": [], "changes": [], "report_url": None, "error": None, "analyzed": False,
            "notes": []}
    if not enabled():
        info["error"] = "Optimizer is not configured (NALA_URL is empty) - ran the original query."
        return sql, info
    if not sql.lstrip().upper().startswith(_QUERY_PREFIXES):
        info["error"] = "Not a query - sent to Spark unchanged."
        return sql, info
    try:
        resp = _session.post(f"{NALA_URL}/v1/analyze", timeout=NALA_TIMEOUT_S, json={
            "sql": sql, "query_id": query_id, "submitted_by": user,
            "options": {"session_timezone": SPARK_SESSION_TZ}})
        resp.raise_for_status()
        result = resp.json()
    except (requests.RequestException, ValueError) as exc:
        log.warning("optimizer unavailable, running original: %s", type(exc).__name__)
        info["error"] = "Optimizer unavailable - ran the original query."
        return sql, info

    if result.get("status") in ("REJECTED", "UNPARSEABLE"):
        # Not something the optimizer handles (DDL, Spark syntax sqlglot can't parse, ...):
        # run as typed and skip the runtime step so no Chat noise is generated.
        info.update(status=result.get("status"), findings=_summary_findings(result.get("findings", [])),
                    error=f"Optimizer: {(result.get('error') or {}).get('message', result.get('status'))} - ran the original query.")
        return sql, info
    rewrite = result.get("rewrite") or {}
    info.update(status=result.get("status"), findings=_summary_findings(result.get("findings", [])),
                changes=rewrite.get("changes") or [], analyzed=True, report_url=_report_url(query_id),
                verdict=rewrite.get("verdict"), notes=result.get("notes") or [])
    if rewrite.get("auto_apply") and rewrite.get("optimized_sql"):
        info["optimized_sql"] = rewrite["optimized_sql"]
        info["executed"] = "optimized"
        return rewrite["optimized_sql"], info
    if rewrite.get("verdict") == "SUGGESTION_ONLY":
        info["error"] = "Suggestions only (not applied automatically) - see findings."
    return sql, info


def tag(sql, query_id):
    return f"{qid_tag(query_id)} {sql}"


def request_runtime_analysis(info):
    """Fire-and-forget: the service polls the Spark UI itself and notifies Google Chat."""
    if not (enabled() and info.get("analyzed")):
        return

    def _go():
        try:
            _session.post(f"{NALA_URL}/v1/runtime-analysis", timeout=NALA_TIMEOUT_S,
                          json={"query_id": info["query_id"], "executed": info["executed"], "notify": True})
        except requests.RequestException as exc:
            log.warning("runtime analysis request failed: %s", type(exc).__name__)

    threading.Thread(target=_go, daemon=True).start()
