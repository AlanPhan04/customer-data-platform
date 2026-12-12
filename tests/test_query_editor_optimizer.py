"""Query editor: Spark backend + Optimize toggle (Nala) + Basic auth.

Spark and Nala are faked; the real end-to-end run is scripts/e2e_query_editor.py.
"""
import importlib
import sys
from pathlib import Path

import pytest
import requests

EDITOR = Path(__file__).resolve().parents[1] / "docker" / "query-editor"


class FakeResp:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def json(self):
        return self.payload


ANALYZE_REWRITE = {
    "status": "NON_COMPLIANT",
    "findings": [{"rule_id": "PRN-003a", "severity": "MAJOR", "title": "YEAR(col) = N", "suggestion": "range",
                  "auto_fixable": True, "location": {"line": 1, "column": 30}}],
    "rewrite": {"verdict": "UNVERIFIED", "auto_apply": True,
                "optimized_sql": "SELECT id FROM t WHERE ts >= DATE'2025-01-01' AND ts < DATE'2026-01-01'",
                "changes": [{"rule_id": "PRN-003a", "description": "YEAR -> range"}]},
}


def _load(monkeypatch, tmp_path, users=None, nala_url="http://nala:8000"):
    monkeypatch.syspath_prepend(str(EDITOR))
    monkeypatch.setenv("NALA_URL", nala_url)
    if users:
        f = tmp_path / "users"
        from werkzeug.security import generate_password_hash
        f.write_text("".join(f"{u}:{generate_password_hash(p)}\n" for u, p in users.items()))
        monkeypatch.setenv("EDITOR_USERS_FILE", str(f))
    else:
        monkeypatch.delenv("EDITOR_USERS_FILE", raising=False)
    for mod in ("auth", "optimizer", "spark_backend", "app"):
        sys.modules.pop(mod, None)
    app_mod = importlib.import_module("app")
    return app_mod


@pytest.fixture
def editor(monkeypatch, tmp_path):
    app_mod = _load(monkeypatch, tmp_path)
    ran, posts = [], []
    monkeypatch.setattr(app_mod.spark_backend, "run_query",
                        lambda sql, user=None: ran.append((sql, user)) or {"columns": ["id"], "rows": [[1]]})
    monkeypatch.setattr(app_mod.optimizer.threading, "Thread",
                        lambda target, daemon: type("T", (), {"start": staticmethod(target)})())
    state = {"analyze": ANALYZE_REWRITE}

    def fake_post(url, timeout, json):
        posts.append((url, json))
        if url.endswith("/v1/analyze"):
            if isinstance(state["analyze"], Exception):
                raise state["analyze"]
            return FakeResp(state["analyze"])
        return FakeResp({"status": "PENDING"}, 202)

    monkeypatch.setattr(app_mod.optimizer._session, "post", fake_post)
    return app_mod.app.test_client(), ran, posts, state


def _q(client, sql, optimize, backend="spark"):
    return client.post("/api/query", json={"backend": backend, "sql": sql, "optimize": optimize})


def test_toggle_off_runs_exactly_what_was_typed(editor):
    client, ran, posts, _ = editor
    r = _q(client, "SELECT id FROM t WHERE YEAR(ts) = 2025", optimize=False)
    assert r.status_code == 200 and "optimization" not in r.get_json()
    assert ran == [("SELECT id FROM t WHERE YEAR(ts) = 2025", "anonymous")] and posts == []


def test_toggle_on_runs_rewrite_with_qid_tag_and_requests_runtime(editor):
    client, ran, posts, _ = editor
    body = _q(client, "SELECT id FROM t WHERE YEAR(ts) = 2025;", optimize=True).get_json()
    opt = body["optimization"]
    assert opt["executed"] == "optimized" and opt["status"] == "NON_COMPLIANT"
    sql_sent = ran[0][0]
    assert sql_sent == f"/* nala:qid={opt['query_id']} */ {ANALYZE_REWRITE['rewrite']['optimized_sql']}"
    analyze = posts[0][1]
    assert analyze["sql"] == "SELECT id FROM t WHERE YEAR(ts) = 2025" and analyze["query_id"] == opt["query_id"]
    assert analyze["submitted_by"] == "anonymous"
    assert posts[1] == ("http://nala:8000/v1/runtime-analysis",
                        {"query_id": opt["query_id"], "executed": "optimized", "notify": True})
    assert opt["report_url"].endswith(f"/reports/{opt['query_id']}")


def test_suggestion_only_runs_original(editor):
    client, ran, _, state = editor
    state["analyze"] = {"status": "NON_COMPLIANT", "findings": [],
                        "rewrite": {"verdict": "SUGGESTION_ONLY", "auto_apply": False, "optimized_sql": None}}
    opt = _q(client, "SELECT a FROM t", optimize=True).get_json()["optimization"]
    assert opt["executed"] == "original" and ran[0][0].endswith(" SELECT a FROM t")


def test_fail_open_when_nala_is_down(editor):
    client, ran, posts, state = editor
    state["analyze"] = requests.ConnectionError("down")
    r = _q(client, "SELECT a FROM t", optimize=True)
    opt = r.get_json()["optimization"]
    assert r.status_code == 200 and opt["executed"] == "original" and "unavailable" in opt["error"]
    assert ran[0][0].endswith(" SELECT a FROM t")
    assert len(posts) == 1  # no runtime-analysis request for a query Nala never saw


def test_rejected_query_runs_original_without_runtime_step(editor):
    client, ran, posts, state = editor
    state["analyze"] = {"status": "REJECTED", "error": {"message": "only SELECT"}, "findings": []}
    _q(client, "WITH x AS (SELECT 1) INSERT INTO t SELECT * FROM x", optimize=True)
    assert len(posts) == 1 and ran


def test_non_query_skips_nala(editor):
    client, ran, posts, _ = editor
    opt = _q(client, "CREATE TABLE t (a INT)", optimize=True).get_json()["optimization"]
    assert posts == [] and opt["executed"] == "original"


def test_other_backends_ignore_the_toggle(editor, monkeypatch):
    client, ran, posts, _ = editor
    import app as app_mod
    monkeypatch.setattr(app_mod, "_run_clickhouse_query", lambda sql: {"columns": ["x"], "rows": [[1]]})
    r = _q(client, "SELECT 1", optimize=True, backend="clickhouse")
    assert r.status_code == 200 and posts == [] and "optimization" not in r.get_json()


def test_basic_auth_required_and_user_is_submitter(monkeypatch, tmp_path):
    app_mod = _load(monkeypatch, tmp_path, users={"alice": "pw"})
    seen = []
    monkeypatch.setattr(app_mod.spark_backend, "run_query", lambda sql, user=None: seen.append(user) or {"columns": [], "rows": []})
    monkeypatch.setattr(app_mod.optimizer._session, "post",
                        lambda url, timeout, json: (_ for _ in ()).throw(requests.ConnectionError()))
    c = app_mod.app.test_client()
    assert c.get("/").status_code == 401
    assert c.get("/api/me", auth=("alice", "wrong")).status_code == 401
    assert c.get("/api/me", auth=("alice", "pw")).get_json()["user"] == "alice"
    c.post("/api/query", json={"backend": "spark", "sql": "SELECT 1", "optimize": False}, auth=("alice", "pw"))
    assert seen == ["alice"]
