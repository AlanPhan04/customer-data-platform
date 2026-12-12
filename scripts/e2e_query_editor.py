"""End-to-end check: query editor -> Nala -> Spark Thrift Server -> runtime analysis -> report -> notification.

Works against the compose stack or anything else exposing the same ports:

    EDITOR_URL=http://localhost:8090 NALA_URL=http://localhost:8000 \
    EDITOR_USER=demo EDITOR_PASSWORD=demo python scripts/e2e_query_editor.py

Needs a partitioned table to query; set E2E_TABLE / E2E_DIM (defaults: shop.events partitioned by `d`
with a timestamp `ts`, and shop.dim_region). Nala must run with the console notifier (no webhook)
so the script can read the message back from /debug/notifications.
Exits non-zero on the first failed check.

Fail-open is checked separately: stop Nala, then run with E2E_PHASE=nala-down.
"""
import os
import sys
import time

import requests

EDITOR = os.environ.get("EDITOR_URL", "http://localhost:8090").rstrip("/")
NALA = os.environ.get("NALA_URL", "http://localhost:8000").rstrip("/")
AUTH = (os.environ.get("EDITOR_USER", "demo"), os.environ.get("EDITOR_PASSWORD", "demo"))
TABLE = os.environ.get("E2E_TABLE", "shop.events")
DIM = os.environ.get("E2E_DIM", "shop.dim_region")
PHASE = os.environ.get("E2E_PHASE", "full")

SQL = (f"SELECT e.d, r.name, count(*) AS c\nFROM {TABLE} e JOIN {DIM} r ON e.id % 2 = r.region_id\n"
       f"WHERE YEAR(e.ts) = 2025\nGROUP BY e.d, r.name")

http = requests.Session()
http.trust_env = False
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        summary()
        sys.exit(1)


def summary():
    ok = sum(1 for _, c in results if c)
    print(f"\n{ok}/{len(results)} checks passed")


def run(sql, optimize, auth=AUTH):
    r = http.post(f"{EDITOR}/api/query", json={"backend": "spark", "sql": sql, "optimize": optimize},
                  auth=auth, timeout=120)
    return r.status_code, r.json() if r.headers.get("content-type", "").startswith("application/json") else {}


def rows(body):
    return sorted(tuple(map(str, r)) for r in body.get("rows") or [])


def nala_down():
    code, off = run(SQL, optimize=False)
    check("toggle OFF still works", code == 200 and off.get("rows"))
    t0 = time.time()
    code, fo = run(SQL, optimize=True)
    fopt = fo.get("optimization") or {}
    check("Nala down: query still runs (original SQL)", code == 200 and fo.get("rows")
          and fopt.get("executed") == "original", str(fo)[:300])
    check("Nala down: user is told why", "unavailable" in (fopt.get("error") or ""), str(fopt.get("error")))
    check("Nala down: same rows as toggle OFF", rows(fo) == rows(off))
    print(f"       fail-open run took {time.time() - t0:.1f}s")
    summary()


def main():
    if PHASE == "nala-down":
        return nala_down()
    # 1. Basic auth
    check("editor rejects requests without login", http.get(f"{EDITOR}/api/me", timeout=10).status_code == 401)
    me = http.get(f"{EDITOR}/api/me", auth=AUTH, timeout=10).json()
    check("editor knows the logged-in user", me.get("user") == AUTH[0], str(me))
    check("editor sees Nala configured", me.get("optimizer") is True, str(me))

    # 2. Toggle OFF = unchanged behaviour
    t0 = time.time()
    code, off = run(SQL, optimize=False)
    check("toggle OFF: query runs on Spark", code == 200 and off.get("rows"), str(off)[:300])
    check("toggle OFF: Nala is not involved", "optimization" not in off)
    print(f"       original: {len(off['rows'])} rows in {time.time() - t0:.1f}s")

    # 3. Toggle ON = analysed, safe rewrite executed, same result
    t0 = time.time()
    code, on = run(SQL, optimize=True)
    opt = on.get("optimization") or {}
    check("toggle ON: query runs", code == 200 and on.get("rows"), str(on)[:300])
    print(f"       optimized: {len(on['rows'])} rows in {time.time() - t0:.1f}s, query_id={opt.get('query_id')}")
    check("toggle ON: Nala analysed it", opt.get("status") == "NON_COMPLIANT", str(opt)[:300])
    rule_ids = {f["rule_id"] for f in opt.get("findings", [])}
    if "PRN-004" not in rule_ids:
        # Documented behaviour (spec REQ-29/31): metadata slower than 500 ms - typically the first
        # DESCRIBE after the Thrift Server started - is skipped, explained in `notes`, and cached
        # for the next analysis. Check exactly that, then use the second run.
        check("metadata timeout is explained to the user", any("took longer than" in n for n in opt.get("notes", [])),
              str(opt.get("notes")))
        time.sleep(2)
        code, on = run(SQL, optimize=True)
        opt = on.get("optimization") or {}
        rule_ids = {f["rule_id"] for f in opt.get("findings", [])}
        print("       (metadata was cold on the first run; re-ran once with the cache filled)")
    check("static findings include PRN-003a (YEAR on ts) and PRN-004 (no partition filter)",
          {"PRN-003a", "PRN-004"} <= rule_ids, str(rule_ids))
    check("toggle ON: the rewrite was executed", opt.get("executed") == "optimized" and opt.get("optimized_sql"))
    check("rewrite no longer wraps ts in YEAR()", "YEAR(" not in opt["optimized_sql"].upper(), opt["optimized_sql"])
    check("optimized result == original result", rows(on) == rows(off),
          f"{rows(on)[:3]} vs {rows(off)[:3]}")
    qid = opt["query_id"]

    # 4. Runtime analysis (Nala polls the Spark monitoring API by the /* nala:qid=... */ tag)
    deadline, rt = time.time() + 90, {}
    while time.time() < deadline:
        rt = http.get(f"{NALA}/v1/runtime-analysis/{qid}", timeout=10).json()
        if rt.get("status") not in (None, "PENDING"):
            break
        time.sleep(1)
    check("runtime analysis found the Spark execution", rt.get("status") == "ANALYZED", str(rt)[:300])
    ex = rt["executions"][0]
    scans = {s["table"]: s for s in ex["scans"]}
    print(f"       Spark: {ex['duration_ms']} ms, {len(ex['stages'])} stages, scans={list(scans)}")
    run_ids = {f["rule_id"] for f in rt.get("findings", [])}
    check("runtime findings include RUN-005 (all partitions read)", "RUN-005" in run_ids, str(run_ids))

    # 5. Report
    rep = http.get(f"{NALA}/reports/{qid}", timeout=10)
    check("report page is served", rep.status_code == 200)
    check("report shows the submitter and the runtime finding", AUTH[0] in rep.text and "RUN-005" in rep.text)
    check("editor links to the same report", opt.get("report_url", "").endswith(f"/reports/{qid}"))

    # 6. Notification (console notifier)
    check("runtime result says a notification was sent", (rt.get("notification") or {}).get("sent") is True,
          str(rt.get("notification")))
    msgs = [m["text"] for m in http.get(f"{NALA}/debug/notifications", timeout=10).json() if qid in m["text"]]
    check("exactly one message for this query", len(msgs) == 1, str(msgs))
    msg = msgs[0]
    print("       message:\n         " + msg.replace("\n", "\n         "))
    check("message names the submitter", f"*{AUTH[0]}*" in msg)
    check("message links the report", f"/reports/{qid}" in msg)
    check("message contains no SQL", "SELECT" not in msg.upper().replace("SELECT *", "") and TABLE + " e" not in msg)
    check("auto-fixed PRN-003a is not reported (optimized SQL ran)", "PRN-003a" not in msg)
    check("PRN-004 / RUN-005 are reported", "PRN-004" in msg and "RUN-005" in msg)

    # 7. Already-optimized query: compliant, nothing rewritten
    good = f"SELECT d, count(*) AS c FROM {TABLE} WHERE d = DATE'2025-08-10' GROUP BY d"
    code, g = run(good, optimize=True)
    gopt = g.get("optimization") or {}
    check("compliant query: runs unchanged", code == 200 and gopt.get("executed") == "original"
          and gopt.get("status") == "COMPLIANT", str(gopt)[:300])

    summary()


if __name__ == "__main__":
    main()
