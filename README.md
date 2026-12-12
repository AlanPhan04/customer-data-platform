# Real-Time Wikipedia Edit Analytics

A real-time analytics platform built on the modern open-source streaming stack: **Kafka →
Flink → ClickHouse**, with an **S3-compatible data lake**, a **Hive-backed catalog**, and a
**Superset** BI layer on top — ingesting a genuine live feed (every edit happening across
Wikipedia right now) and turning it into queryable, continuously-updating statistics. All wired
together and reproducible with one command.

![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![Kafka](https://img.shields.io/badge/Kafka-4.3.1-231F20?logo=apachekafka&logoColor=white)
![Flink](https://img.shields.io/badge/Flink-1.20.5-E6526F?logo=apacheflink&logoColor=white)
![ClickHouse](https://img.shields.io/badge/ClickHouse-latest-FFCC01?logo=clickhouse&logoColor=black)
![Superset](https://img.shields.io/badge/Superset-6.1.0-20A6C9?logo=apachesuperset&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.9+-3776AB?logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-yellow.svg)

## What this is

[Wikimedia EventStreams](https://stream.wikimedia.org) publishes a genuine, continuous,
no-API-key-required push feed of every edit happening across every Wikimedia project, right now.
This platform ingests that live feed into Kafka, cleans and windows it with Flink SQL into
per-wiki, per-minute edit statistics, mirrors the raw feed into a data lake, bridges the
aggregated stats into ClickHouse with a PyFlink job, and makes the result queryable from a BI
dashboard — a complete, working streaming pipeline you can stand up locally and watch update in
real time.

## Architecture

```mermaid
flowchart LR
    WM[("Wikimedia EventStreams<br/>live SSE feed")] --> ING["wikimedia_producer.py<br/>(always-on ingest service)"]
    ING --> BRONZE[("Kafka<br/>wikipedia_edits")]

    subgraph Flink["Flink 1.20.5 cluster"]
        SQL["Flink SQL<br/>cast/clean + 1-min TUMBLE aggregation"]
        PY["PyFlink job<br/>wikipedia_stats_to_clickhouse_job.py"]
    end

    BRONZE --> SQL
    SQL --> GOLD[("Kafka<br/>wikipedia_edits_gold")]
    SQL --> STATS[("Kafka<br/>wikipedia_edit_stats")]
    SQL -.mirrors raw data.-> RUSTFS[("RustFS<br/>S3-compatible lake")]
    HIVE["Hive Metastore"] -.catalog.-> RUSTFS

    STATS --> PY --> CH[("ClickHouse")]
    CH --> SS["Superset<br/>dashboards"]
    QE["Query Editor<br/>(web UI)"] -.-> GW["Flink SQL Gateway"] -.-> Flink
    QE -.-> CH
```

**The pipeline, in order:**

1. `pipeline/ingestion/wikimedia_producer.py` connects to Wikimedia's live SSE stream and
   publishes every real edit event into the Kafka **bronze** topic `wikipedia_edits` — no
   generation or seeding step, it's already flowing as soon as the stack is up.
2. Flink SQL casts/flattens bronze data into a typed **gold** topic
   (`wikipedia_edits_gold`), mirrors the raw bronze data into RustFS via a Hive Metastore-backed
   catalog, and runs a **1-minute tumbling-window aggregation** over the gold stream — grouped by
   wiki — into `wikipedia_edit_stats` (edit counts, bot vs. human split, distinct editors, average
   byte delta per window).
3. A PyFlink job bridges `wikipedia_edit_stats` into **ClickHouse**.
4. **Superset** queries ClickHouse for dashboards.

Alongside the data pipeline itself, every Flink job's own health metrics (uptime, restarts,
checkpoint stats) flow out to **Prometheus/Grafana** (live) and **ClickHouse** (persistent) — see
[Flink job metrics](#flink-job-metrics).

## Quick start

```bash
git clone <this-repo>
cd customer-data-platform
pip install -r requirements.txt

# Builds the custom images and brings up the whole stack. Kafka topics, live Wikipedia
# ingestion, the Flink SQL pipeline, the PyFlink→ClickHouse job, and Superset's ClickHouse
# connection are all provisioned and started automatically.
docker compose up -d --build
```

That's it — no data to seed, it's a live feed. Give it a minute to finish bootstrapping and let
the first 1-minute aggregation window close, then open http://localhost:8088 (Superset, `admin` /
`admin`) and query `wikipedia_edit_stats`, or explore the running pipelines at
http://localhost:8081.

**Prerequisites:** Docker Desktop (engine running) and Python 3.9+ (only needed for running the
test suite locally).

<details>
<summary>Tearing down / starting fresh</summary>

```bash
docker compose down -v   # full reset, including data volumes
docker compose up -d --build
```

Kafka and ClickHouse have no persistent volumes by design (dev/demo simplicity), so a plain
`docker compose down` (no `-v`) followed by `up` loses topics/tables; `stop` / `start` preserves
everything.
</details>

## Services

| Service | URL | Notes |
|---|---|---|
| 🧭 Query Editor | http://localhost:8090 | Browser SQL editor for Flink SQL, ClickHouse and Spark SQL · `demo` / `demo` (local only) — see [below](#query-editor) |
| ⚡ Spark Thrift Server | `localhost:10000` (JDBC/HiveServer2), http://localhost:4040 (Spark UI) | Spark 4.1.4 + Iceberg 1.12.0 (format v3) on the same Hive Metastore; `lake` = Iceberg catalog |
| 🦁 Nala (opt-in) | http://localhost:8000/docs | SparkSQL optimizer behind the editor's **Optimize** toggle — `--profile nala`, see [below](#optimize-toggle-nala) |
| 🔗 Flink Web UI | http://localhost:8081 | Job status for the running SQL pipelines |
| 🔍 Flink SQL Gateway | http://localhost:8083 | REST endpoint the query editor (and anything else) submits Flink SQL through |
| 🪣 RustFS console | http://localhost:9001 | Raw data lake (S3-compatible) · `rustfsadmin` / `rustfsadmin` |
| 📊 ClickHouse HTTP | http://localhost:8123 | `wikipedia_edit_stats` table · `default` / `clickhouse` |
| 📈 Superset | http://localhost:8088 | `admin` / `admin` — ClickHouse connection is pre-wired |
| 📨 Kafka UI | http://localhost:8085 | Browse topics/messages/consumer groups — no login |
| 📉 Prometheus | http://localhost:9090 | Scrapes `jobmanager`/`taskmanager:9249` — Flink job-level metrics, live |
| 📈 Grafana | http://localhost:3001 | `admin` / `admin` — Prometheus datasource + starter dashboard pre-wired |
| Kafka | `localhost:9094` (host) / `kafka:9092` (containers) | KRaft mode, no ZooKeeper |
| Hive Metastore | `hive-metastore:9083` | Backs the Flink `hive_catalog` |

### Query Editor

A purpose-built web SQL editor at **http://localhost:8090** for three backends (Flink SQL, ClickHouse, Spark SQL)
(`docker/query-editor/`), styled after the BigQuery console — light theme, Google blue accents,
an "Explorer" tree on the left, a tabbed editor, and a results panel with a job status line
("Query complete (0.4 sec elapsed) · 3 rows") plus an "Execution details" tab:

- **Explorer** — sidebar tree of catalogs/databases/tables/columns for whichever backend is
  selected; click a table to drop a `SELECT * ... LIMIT 100` starter into the editor
- **Multiple tabs**, each with its own backend, SQL, and results
- **Multiple queries per tab** — write several `;`-separated statements and hit Run: with no
  text selected, every statement runs in order (stops at the first failure); select part of the
  editor and only the statement(s) in that selection run. More than one statement in a run shows
  a row of chips above the results (one per statement, ✓/✗ + row count) — click a chip to see
  that statement's own results and execution details
- **Query history** (kept in the browser, click any past query to reload it)
- **Syntax highlighting**, per-query execution stats, and CSV export of results

It's deliberately not a generic client — it only knows these three backends, reusing the same
integration paths already proven elsewhere in the stack (the SQL Gateway REST API, ClickHouse's
HTTP interface, and the HiveServer2 protocol of Spark's Thrift Server through PyHive). An earlier version of this stack also ran CloudBeaver (DBeaver's
web edition) alongside it for ClickHouse specifically, since CloudBeaver Community Edition has no
way to register a brand-new custom JDBC driver without rebuilding it from source — verified by
checking its GraphQL API directly (no driver-creation mutation exists, and the built-in
`generic:*` drivers are compiled in, not user-addable) — so it could never reach Flink SQL Gateway
either way. Once the query editor above covered both backends, CloudBeaver stopped adding
anything and was dropped.

A couple of things worth knowing about the Flink side of the custom editor:
- **Flink sessions are stateful.** The editor keeps one long-lived Flink SQL Gateway session
  (auto-registering the `hive_catalog`, so pipeline tables are queryable immediately), so a
  `CREATE TABLE` in one query stays visible to later ones — but if the gateway restarts, hit
  "Reset Flink session" and re-run your `CREATE TABLE`. The schema browser uses its own separate,
  throwaway session so browsing never disturbs your query session's current catalog.
- **Ad-hoc Flink queries share task slots with the streaming pipeline.** Every Flink SQL query —
  even a `SELECT ... LIMIT 5` — starts a real job that holds a task slot until it finishes. The
  cluster runs 40 slots against a handful of permanently-running pipeline jobs to leave headroom;
  if query results never arrive, check http://localhost:8081 for jobs stuck in `CREATED` (means
  no slots free) and cancel ones you don't need.
- **Names like `default` need backticks** (e.g. `` `hive_catalog`.`default`.`wikipedia_edits` ``)
  — it's a reserved keyword in Flink SQL. The schema browser handles this for you automatically.

### Optimize toggle (Nala)

With the **Spark SQL** backend selected, the toolbar shows an **Optimize** checkbox (off by
default, remembered per browser). When it is on, each query goes through
[Nala](https://github.com/AlanPhan04/nala) before it reaches Spark:

1. Nala analyses the query (≤ 2 s) and returns findings plus, when it can prove the change is
   safe, a rewritten query. Only a rewrite marked `auto_apply` is executed; otherwise the original
   runs. If Nala is down, slow or rejects the statement, the original runs unchanged (fail-open).
2. The statement is sent with a `/* nala:qid=<id> */` tag, so Nala can find that exact run in
   the Spark UI afterwards and look at skew, spill, shuffle sizes, full scans and repeated scans.
3. The **Optimizer** result tab shows what ran (original or optimized), the findings, the
   original/optimized SQL side by side and a link to Nala's report. Problems found after the run
   are posted to Google Chat (who ran it, the top issues and the report link, never the SQL).

The editor uses HTTP Basic auth (`docker/query-editor/users.example` holds a local-only
`demo` / `demo` account; set `EDITOR_USERS_FILE` to a real `user:<werkzeug hash>` file anywhere
else) so Chat messages can say who ran the query.

```bash
git clone git@github.com:AlanPhan04/nala.git ../nala      # private; or set NALA_SRC
docker compose --profile nala up -d --build
# optional: NALA_GCHAT_WEBHOOK_URL=https://chat.googleapis.com/... (without it: console notifier,
# messages at http://localhost:8000/debug/notifications)
python scripts/e2e_query_editor.py   # editor -> Nala -> Spark -> report -> notification check
```

Spark pins (`docker/spark-thrift/versions.env`) are load-bearing like the others: Iceberg 1.12.0
ships runtimes for Spark 3.5/4.0/4.1 only, and `hadoop-aws` must match the Hadoop jars inside the
Spark distribution (3.4.2 for Spark 4.1.4).

### Why a SQL Gateway instead of a notebook UI

Zeppelin — the obvious choice for a Flink SQL notebook — turned out to be a dead end: its latest
release (0.12.1) hard-codes Flink shim support only through 1.17 (confirmed by decompiling its
`FlinkShims` class), so it can't drive a 1.20.5 cluster. Flink ships its **own SQL Gateway** in
the exact same distribution as the cluster, so there's zero version-compatibility risk. The query
editor above talks to it over its
[REST API](https://nightlies.apache.org/flink/flink-docs-release-1.20/docs/dev/table/sql-gateway/rest/);
you can also submit SQL interactively with `docker exec -it sql-client /opt/flink/bin/sql-client.sh`.

### Hive Metastore audit trail

Every event Hive Metastore can fire — all 32 methods `MetaStoreEventListener` declares in Hive
3.1.3, confirmed with `javap` against the real jar rather than assumed: table/database/partition
DDL, functions, constraints, the ISchema/SchemaVersion schema registry, catalogs, ACID
transactions, config changes — is published to Kafka and flows through the same lake/warehouse
machinery as the rest of the platform, instead of sitting in a log file nobody queries:

```
Hive Metastore operation
        │
        ▼  (HiveEventListener, docker/hive-metastore/audit-listener/)
Kafka topic: hive_metastore_audit
        │
        ├──▶ mirrored to RustFS (s3a://raw/hive_metastore_audit) via sql/storage.sql
        │
        └──▶ PyFlink bridge (pipeline/processing/hive_metastore_audit_to_clickhouse_job.py)
                    │
                    ▼
             ClickHouse: hive_metastore_audit
```

**One shape for every event, and it's the full event — not a summary.** `HiveEventListener`
overrides every method Hive's `MetaStoreEventListener` exposes and funnels all of them through a
single `publish()` call, so every row in `hive_metastore_audit` has exactly the same four
columns:

| Column | Meaning |
|---|---|
| `event_type` | The Hive event's Java class name (`CreateTableEvent`, `DropFunctionEvent`, `AddPrimaryKeyEvent`, ...) |
| `details` | The event's **full payload** as a JSON string — every getter on the event object (`getTable()`, `getOldTable()`/`getNewTable()`, `getPartitions()`, `getFunction()`, ...), extracted via reflection rather than hand-written per event type, so a new Hive event is captured automatically with no code change needed. Nested Hive/Thrift objects (`Table`, `StorageDescriptor`, `Partition`, ...) are rendered with their own `toString()`, which Thrift's codegen already implements as a complete recursive dump of every set field — the real event content, not a boiled-down identifier. |
| `success` | Whether the underlying operation succeeded |
| `event_time` | When the listener observed it (UTC) |

Query it like anything else once the stack is up:

```sql
SELECT event_type, details, success, event_time
FROM hive_metastore_audit
ORDER BY event_time DESC
LIMIT 20;
```

**It can never fail a Hive operation.** This is a *post*-event listener — by the time any handler
runs, the underlying operation has already committed in the metastore's database. Hive still
propagates an exception thrown from a post-event listener back to the client as an RPC failure
even though the operation succeeded, so every publish is fire-and-forget
(`KafkaProducer.send()` with a callback, never `.get()`) with every exception caught and logged,
never rethrown. Verified directly: stop the `kafka` container and run `CREATE TABLE`/`DROP TABLE`
against `hive_catalog` — both still succeed normally.

The listener class is compiled from `docker/hive-metastore/audit-listener/` in a Maven build
stage and dropped into `/opt/hive/auxlib`, the same mechanism already used for the MySQL and S3
driver jars in that image.

### Kafka Authorizer audit trail

Kafka has no native "publish audit events to a topic" option, but it does have a built-in
per-operation audit mechanism: the pluggable **Authorizer**, which every broker request —
produce, fetch, describe, create-topic, consumer group joins, everything — passes through, from
every client in the stack (both producers, every Flink job, Kafka UI), not just one script:

```
Any client's request to the kafka broker
        │
        ▼  (StandardAuthorizer, logged by kafka.authorizer.logger)
kafka-authorizer.log  (shared kafka-logs volume)
        │
        ▼  (kafka_authorizer_audit_shipper.py, tails the log)
Kafka topic: kafka_authorizer_audit
        │
        ├──▶ mirrored to RustFS (s3a://raw/kafka_authorizer_audit) via sql/storage.sql
        │
        └──▶ PyFlink bridge (pipeline/processing/kafka_authorizer_audit_to_clickhouse_job.py)
                    │
                    ▼
             ClickHouse: kafka_authorizer_audit
```

| Column | Meaning |
|---|---|
| `principal` | Always `User:ANONYMOUS` — this stack has no SASL, so there's no authenticated identity |
| `host` | The client's IP — the closest available "who" without SASL |
| `decision` | `ALLOWED` or `DENIED` |
| `operation` | `WRITE`, `READ`, `DESCRIBE`, `CLUSTER_ACTION`, ... |
| `resource_type`, `resource_pattern_type`, `resource_name` | e.g. `Topic`, `LITERAL`, `wikipedia_edits` |
| `request_type` | The Kafka API the request came in as (`Produce`, `Metadata`, `JoinGroup`, ...) |
| `resource_ref_count`, `rule` | How many resources the check covered, and which authorization rule decided it (`DefaultAllow`, since this stack sets no ACLs) |
| `event_time` | When the broker made the decision |

```sql
SELECT principal, decision, operation, host, resource_type, resource_name, request_type, event_time
FROM kafka_authorizer_audit
WHERE request_type = 'Produce'
ORDER BY event_time DESC
LIMIT 20;
```

**Enabling it took two things.** `KAFKA_AUTHORIZER_CLASS_NAME` turns on `StandardAuthorizer`
(the KRaft-native authorizer), and `KAFKA_ALLOW_EVERYONE_IF_NO_ACL_FOUND: "true"` is required
alongside it — this stack defines no ACLs at all, and `StandardAuthorizer` denies by default
without a matching one, which would otherwise break every existing client (both producers,
every Flink job, Kafka UI) the instant the authorizer turned on.

**Getting the log line, not just a denial, took a log4j override.** Kafka's own convention only
logs `ALLOWED` decisions at DEBUG (`DENIED` logs at INFO) — with everything allowed by default,
INFO alone would leave `kafka-authorizer.log` empty. `docker/kafka/log4j2.yaml` is
bind-mounted over the image's `/etc/kafka/docker/log4j2.yaml` with `kafka.authorizer.logger`
bumped to DEBUG (confirmed directly against a real broker that this is the file its
`KafkaDockerWrapper` regenerates `/opt/kafka/config/log4j2.yaml` from on every container start —
editing the generated file in place doesn't survive a restart).

**The shipper only tails, never backfills.** `kafka_authorizer_audit_shipper.py` starts reading
from the current end of `kafka-authorizer.log` and forwards new lines only, the same live-feed
model as `wikimedia_producer.py` rather than an exactly-once log-shipping guarantee.

### Flink job metrics

"Query-level" and "job-level" are the same thing in this platform: every SQL statement submitted
— the streaming pipeline jobs, every PyFlink bridge job, ad-hoc queries through the SQL Gateway —
becomes its own distinct Flink job. Both outputs below read the exact same job-scoped metric
registrations (uptime, restarts, checkpoint stats — not per-task/per-operator throughput):

```
Flink job (JobManager/TaskManager metric registry)
        │
        ├──▶ metrics.reporter.prom (stock PrometheusReporterFactory)
        │           │
        │           ▼
        │    Prometheus (:9090) ──▶ Grafana (:3001, pre-provisioned datasource + dashboard)
        │
        └──▶ metrics.reporter.kafka (FlinkMetricReporter, docker/flink/metrics-reporter/)
                    │
                    ▼
             Kafka topic: flink_job_metrics
                    │
                    └──▶ PyFlink bridge (pipeline/processing/flink_job_metrics_to_clickhouse_job.py)
                                │
                                ▼
                         ClickHouse: flink_job_metrics
```

| Column | Meaning |
|---|---|
| `job_id`, `job_name` | Flink's own job identity |
| `metric_name` | e.g. `uptime`, `numRestarts`, `lastCheckpointDuration`, `lastCheckpointSize`, `numberOfCompletedCheckpoints` — Histograms expand into `_mean`/`_min`/`_max`/`_p50`/`_p95`/`_p99` rows |
| `metric_value` | Always numeric — non-numeric Gauges (e.g. `lastCheckpointExternalPath`, a String) are dropped, matching the stock Prometheus reporter's own convention |
| `report_time` | When `FlinkMetricReporter.report()` ran (every `metrics.reporter.kafka.interval`, 30s) |

```sql
SELECT job_name, metric_name, metric_value, report_time
FROM flink_job_metrics
WHERE metric_name = 'uptime'
ORDER BY report_time DESC
LIMIT 20;
```

**Job-scope filtering happens in code, not just config.** Flink's generic
`metrics.reporter.<name>.filter.includes` matches on a "logical scope" string pattern first, then
a metric's name, then its type (`<logical-scope-pattern>:<name-pattern>:<types>` — confirmed
against Flink 1.20.5's own `DefaultMetricFilter.parse()`) — it's set here (`jobmanager.job:*:*`)
for the stock Prometheus reporter, which has no custom code of ours to lean on.
`FlinkMetricReporter` doesn't rely on that string pattern at all: it inspects each
`MetricGroup`'s own scope variables directly in `notifyOfAddedMetric()`, keeping a metric only if
it carries `<job_id>`/`<job_name>` and none of the task/operator/subtask variables Flink
registers further down the hierarchy (`<task_name>`, `<task_id>`, `<task_attempt_id>`,
`<subtask_index>`, `<operator_id>`, `<operator_name>`) — a scope-guaranteed filter rather than a
name-pattern approximation.

**It can never slow down or fail a running job.** Same reasoning as the Hive Metastore listener
above: every `report()` call only reads already-registered metrics, and every `KafkaProducer.send()`
is fire-and-forget with the callback only logging failures, never propagating them.

**`flink-metrics-prometheus` is already bundled** in the Docker Hub Flink image
(`flink:1.20.5-scala_2.12-java11`) as a proper Flink plugin at
`/opt/flink/plugins/metrics-prometheus/` (isolated classloader, auto-discovered by
`PluginManager`) — confirmed directly rather than assumed, so `docker/flink/Dockerfile` doesn't
fetch or copy it at all. Adding a second copy to `/opt/flink/lib/` (tried once) makes Flink log
"Multiple implementations of the same MetricReporter were found in 'lib' and/or 'plugins'" and
pick one ambiguously — only `kafka-clients` (for `FlinkMetricReporter`'s own use) needs fetching.

## Project structure

```
docker-compose.yml            The whole stack
pipeline/
  ingestion/                  Wikimedia EventStreams -> Kafka bridge (wikimedia_producer.py)
  processing/                 PyFlink job: Kafka -> ClickHouse bridge
sql/                          Flink SQL: bronze/gold/stats tables + streaming inserts
docker/                       One subfolder per technology
  flink/                      Custom Flink 1.20.5 image (PyFlink + connectors) + flink-conf.yaml + metrics-reporter/ (FlinkMetricReporter)
  hive-metastore/             Custom Hive Metastore image (MySQL + S3 drivers + audit-listener/) + hive-conf/
  kafka/                      log4j2.yaml (authorizer logging) + audit-shipper/ (kafka_authorizer_audit_shipper.py image)
  clickhouse/                 wikipedia_edit_stats + hive_metastore_audit + kafka_authorizer_audit + flink_job_metrics table DDL
  query-editor/                Web SQL editor (Flink SQL Gateway + ClickHouse + Spark SQL, Optimize toggle via Nala)
  spark-thrift/                Spark 4.1.4 Thrift Server image (+ Iceberg 1.12.0, hadoop-aws), versions.env, conf/
  wikimedia-ingest/            Ingest service image (script itself is bind-mounted, see pipeline/ingestion/)
  prometheus/                  Scrape config for the Flink job-metrics reporter
  grafana/                     Auto-provisioned Prometheus datasource + starter dashboard
scripts/                      Kafka topic setup, idempotent metastore init, e2e_query_editor.py
tests/                        pytest unit tests
```

## Notable engineering decisions

- **A real live data source, not a generator.** The platform used to run on Faker-generated fake
  FMCG data. It's now fed by [Wikimedia EventStreams](https://stream.wikimedia.org)
  (`stream.wikimedia.org/v2/stream/recentchange`), a genuine continuous Server-Sent-Events push of
  every edit across all Wikimedia projects — publicly documented, no API key or signup, and
  (fittingly) backed by Wikimedia's own internal Kafka cluster. The other real-time source
  considered, Road511's live traffic API, needs a paid key after a 14-day trial, which doesn't fit
  a repo meant to `docker compose up` with zero setup.
- **A windowed aggregation, not a join.** With everything coming from one live stream instead of
  several static reference tables, the analytics table is built with a genuine Flink `TUMBLE`
  table-valued function (1-minute windows, grouped by wiki) rather than a join — a more honestly
  "streaming" showcase of what Flink SQL is for.
- **A homogeneous audit trail, not per-event special-casing.** The Hive Metastore listener
  (see [below](#hive-metastore-audit-trail)) extracts its `details` field — the event's full
  payload — via reflection instead of hand-writing a getter chain per event type, so covering a
  new Hive event never needs a schema change.
- **RustFS, not MinIO.** MinIO's open-source edition was archived in April 2026 — no further free
  images are published. RustFS is an actively-maintained, Apache-2.0, drop-in S3-API replacement.
- **Flink 1.20.5, not the latest 2.x release.** At time of writing, Flink 2.3 has no
  `flink-connector-kafka` release yet, which would break the core pipeline. 1.20.5 is the newest
  release with a confirmed-working Kafka connector.
- **ClickHouse via its MySQL wire protocol, not JDBC.** `flink-connector-jdbc` has no ClickHouse
  dialect yet, so the PyFlink sink connects through ClickHouse's built-in MySQL-compatible port
  (9004) instead — see the comment in `pipeline/processing/wikipedia_stats_to_clickhouse_job.py`.
- **A custom metric reporter, not a REST-polling shipper, for Flink job metrics.** Unlike the two
  audit trails above (which tail a log or listener callback), Flink job metrics needed a genuine
  push at a regular interval — Flink's own `Scheduled.report()` callback provides that natively
  via `metrics.reporter.<name>.interval`, so `FlinkMetricReporter` (see
  [above](#flink-job-metrics)) is a real `MetricReporter` SPI implementation rather than a service
  polling the JobManager REST API. It shares one job-scope metric snapshot with the stock
  Prometheus reporter instead of maintaining a second, separate collection path.

## Tests

```bash
pytest tests/
```

## License

[MIT](LICENSE)
