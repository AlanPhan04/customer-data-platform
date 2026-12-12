# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A working Kafka → Flink → ClickHouse real-time analytics platform, containerized end-to-end with
Docker Compose. It ingests a genuine live feed — [Wikimedia EventStreams](https://stream.wikimedia.org)'
continuous Server-Sent-Events push of every edit across all Wikimedia projects — cleans it and
computes 1-minute windowed edit statistics with Flink SQL, mirrors the raw feed into an
S3-compatible data lake (RustFS) via a Hive Metastore catalog, bridges the aggregated stats into
ClickHouse by a PyFlink job, and makes them queryable from Superset and a built-in web SQL editor.
See `README.md` for the full architecture diagram and service list.

## Commands

```bash
# Bring up the whole stack (builds custom images, provisions Kafka topics, starts live
# Wikipedia ingestion, the Flink SQL pipeline, the PyFlink->ClickHouse job, and Superset's
# ClickHouse connection automatically - no seed step, it's a live feed)
docker compose up -d --build

# Full reset (Kafka and ClickHouse have no persistent volumes, so -v wipes their data too)
docker compose down -v
docker compose up -d --build

# Tests
pytest tests/
pytest tests/test_wikimedia_producer.py::test_produce_event_publishes_with_wiki_as_key  # single test
```

Rebuilding a single service after editing its Dockerfile/code (avoids `--build` recreating
unrelated running containers — `docker compose up -d --build <name>` alone still triggers a
wider rebuild in this compose file; build then up as two steps instead):

```bash
docker compose build query-editor && docker compose up -d query-editor
```

Bootstrap logs (bronze/gold table creation, streaming job submission) are on `sql-client`;
live ingestion logs (Wikimedia connection status, reconnects) are on `wikimedia-ingest`:

```bash
docker logs sql-client
docker logs wikimedia-ingest
```

Flink job status: http://localhost:8081. Every service's URL/credentials are in
`README.md`'s Services table.

## Architecture

**Pipeline flow**: `pipeline/ingestion/wikimedia_producer.py` (its own always-on Docker Compose
service, `restart: unless-stopped`) connects to Wikimedia's live SSE stream and publishes every
real edit event into Kafka **bronze** topic `wikipedia_edits` → Flink SQL (`sql/init.sql`,
`sql/storage.sql`, `sql/insert.sql`, run once by the `sql-client` container's bootstrap script)
casts/flattens bronze data into the typed **gold** topic `wikipedia_edits_gold`, mirrors bronze
data into RustFS (`s3a://raw/...`) via a Hive Metastore-backed catalog, and runs a 1-minute
`TUMBLE` window aggregation over the gold stream (grouped by wiki) into `wikipedia_edit_stats` →
`pipeline/processing/wikipedia_stats_to_clickhouse_job.py` (a PyFlink Table API job, submitted by
the same bootstrap script) bridges `wikipedia_edit_stats` into ClickHouse → Superset and the query
editor read from ClickHouse.

**Why three SQL files**: `sql/init.sql` defines the bronze/gold/stats Kafka tables in Flink's
default in-memory catalog (lost on session end). `sql/storage.sql` creates the persistent Hive
catalog and its raw-mirror-to-RustFS table. `sql/insert.sql` has the actual streaming
`INSERT INTO ... SELECT` statements. All three **must run in one `sql-client.sh` session** — the
in-memory catalog tables from `init.sql` don't exist in a fresh session, so splitting these into
separate `-f` invocations silently breaks everything downstream. The bootstrap `command:` in
`docker-compose.yml` concatenates them into one file before running.

**Docker image structure** (`docker/`): `flink/` builds a custom Flink 1.20.5 image with PyFlink
and the Kafka/Hive/JDBC connector jars, plus the raw Hadoop classpath the Hive connector needs
(it's shaded for Hive's own deps but not Hadoop itself — this is a real, easy-to-miss gap).
`hive-metastore/` bakes in the MySQL JDBC driver and hadoop-aws/aws-sdk (needed because
`fs.defaultFS` is `s3a://raw`), plus a small custom `MetaStoreEventListener`
(`audit-listener/`, compiled in a Maven build stage and dropped into `/opt/hive/auxlib`
alongside the other jars) that publishes every metastore event to the `hive_metastore_audit`
Kafka topic — see "Hive Metastore audit trail" below. `query-editor/` is a small Flask app +
vanilla-JS frontend, not a
generic SQL client — it only knows the Flink SQL Gateway (REST, session-based), ClickHouse
(HTTP interface) and Spark's Thrift Server (`spark_backend.py`, PyHive). For Spark it can route
each query through Nala, the SparkSQL optimizer (`optimizer.py`): analyse → run the rewrite only
if Nala marks it `auto_apply` → tag the statement `/* nala:qid=<id> */` → ask Nala for a runtime
analysis in the background. It fails open: any Nala error or a > 2 s analysis runs the original
query. Basic auth (`auth.py`, users file mounted as a compose secret) supplies the submitter name
Nala puts in its Google Chat messages. `spark-thrift/` builds Spark 4.1.4 from the Apache tarball
plus the Iceberg 1.12.0 runtime and hadoop-aws; its pins in `versions.env` must move together (see
the comments there). The `nala` service is behind the `nala` compose profile because it builds
from a private sibling checkout (`NALA_SRC`, default `../nala`). `wikimedia-ingest/` only installs Python deps at build time — the actual
`wikimedia_producer.py` script is bind-mounted in from `pipeline/ingestion/` (same pattern as the
PyFlink jobs under `pipeline/processing/` being mounted into the Flink image), so editing the
script doesn't require a rebuild. `kafka/` holds everything Kafka-technology-specific: a
`log4j2.yaml` bind-mounted straight into the stock `apache/kafka` image (no build of its own),
plus `audit-shipper/`, which follows the same install-deps-only, bind-mount-the-script pattern
as `wikimedia-ingest/` for `kafka_authorizer_audit_shipper.py` — see "Kafka Authorizer audit
trail" below. `flink/` also nests `metrics-reporter/`, a small Maven module compiled in that
Dockerfile's own build stage — see "Flink job metrics" below. Each subfolder under `docker/` is
one technology, same as `hive-metastore/` nesting its own `audit-listener/` rather than that
living as a sibling top-level folder. `prometheus/` is config-only (no build): a scrape config
for the Flink job-metrics reporter.

**Version pins are load-bearing, not arbitrary** — read the comments in `docker-compose.yml` and
`docker/flink/Dockerfile` before bumping any of them:
- Flink is pinned to 1.20.5, not the newest 2.x release, because Flink 2.3 has no
  `flink-connector-kafka` build yet.
- MinIO was replaced with RustFS because MinIO's OSS edition was archived (no more free images).
- ClickHouse is reached via its MySQL wire-protocol port (9004), not JDBC — `flink-connector-jdbc`
  has no ClickHouse dialect, and the `mysql-connector-java` driver version matters (newer
  `mysql-connector-j` releases fail against ClickHouse's MySQL-protocol emulation with a
  "Buffer length is less than expected payload length" error; the older classic driver works).
- Zeppelin was tried and rejected as the Flink SQL editor (hard version wall — its interpreter
  only supports Flink through 1.17). CloudBeaver was tried too but only ever worked for ClickHouse
  — its Community Edition can't register a new custom JDBC driver without a from-source rebuild
  (verified via its GraphQL API: no driver-creation mutation exists), so it could never reach
  Flink. Once the custom query editor covered both backends it made CloudBeaver redundant, so
  it's not part of the stack — the query editor is the only SQL client now.
- Wikimedia EventStreams was picked over the other real-time source evaluated (Road511's live
  traffic API) because Road511 needs a paid API key after a 14-day trial — incompatible with a
  repo meant to `docker compose up` with zero setup. EventStreams needs no auth at all.

**Hive Metastore audit trail**: `docker/hive-metastore/audit-listener/` (a tiny Maven project,
compiled in the Hive Metastore Dockerfile's build stage) implements `HiveEventListener`, a
`MetaStoreEventListener` registered via `hive.metastore.event.listeners` in
`docker/hive-metastore/hive-conf/hive-site.xml`. It overrides all 32 methods the base class
declares in Hive 3.1.3 (confirmed via `javap` against the real jar, not assumed — see the
`docker/hive-metastore/audit-listener/pom.xml` comment) and funnels all of them through one
`publish(ListenerEvent)` method, so every event type produces the same four-field JSON shape:
`event_type` (the event's Java class simple name), `details` (the event's **full payload**,
extracted via reflection over every getter on the event object rather than per-type code —
nested Hive/Thrift objects like Table/StorageDescriptor/Partition are rendered with their own
`toString()`, which Thrift's codegen already implements as a complete recursive field dump, so
this is the real event content rather than a hand-picked identifier; new event types are
captured automatically with no schema change), `success`, `event_time`. It publishes to the
`hive_metastore_audit` Kafka topic, which flows through the same pipeline shape as everything
else: mirrored to RustFS via `sql/storage.sql`, and bridged into ClickHouse by
`pipeline/processing/hive_metastore_audit_to_clickhouse_job.py`. Because it's a post-event
listener — the operation has already committed by the time it fires — every `publish()` call is
fire-and-forget (`KafkaProducer.send()` with a callback, never `.get()`) with all exceptions
caught and just logged. Letting an exception escape here would surface as a client-visible RPC
failure even though the underlying operation already succeeded, so a Kafka outage must never be
allowed to make a Hive statement look like it failed. Not every method declared on some Hive
metastore listener interfaces exists on `MetaStoreEventListener` in 3.1.3 specifically (the
transaction hooks `onOpenTxn`/`onCommitTxn`/`onAbortTxn` don't, for example) — the Maven build
fails loudly with "method does not override" if a method that was assumed present turns out not
to be, which is how the working set in this file was arrived at.

**Kafka Authorizer audit trail**: Kafka has no native "publish audit events to a topic" option,
but it does have a built-in per-operation audit mechanism: the pluggable `Authorizer`
(`org.apache.kafka.metadata.authorizer.StandardAuthorizer` in KRaft mode), which every broker
request — produce, fetch, describe, create-topic, consumer group joins, everything — passes
through, from every client in the stack (both producers, every Flink job, Kafka UI), not just
`wikimedia_producer.py`. It's enabled on the `kafka` service via `KAFKA_AUTHORIZER_CLASS_NAME`
and `KAFKA_ALLOW_EVERYONE_IF_NO_ACL_FOUND: "true"` — required because this stack defines no
ACLs at all, and `StandardAuthorizer` denies by default without a matching one, which would
otherwise break every existing client the moment the authorizer turns on. There's no SASL in
this stack, so every principal it sees is `User:ANONYMOUS` — `host` (the client's IP) is the
closest available "who". Each decision is logged by `kafka.authorizer.logger` to
`kafka-authorizer.log`; Kafka's own convention only logs `ALLOWED` decisions at DEBUG (`DENIED`
logs at INFO), so `docker/kafka/log4j2.yaml` (bind-mounted over the image's
`/etc/kafka/docker/log4j2.yaml` — verified that's the file its `KafkaDockerWrapper` actually
reads to regenerate `/opt/kafka/config/log4j2.yaml` on every container start, not the final path
itself) bumps that one logger to DEBUG, otherwise `allow.everyone.if.no.acl.found=true` means
almost nothing would ever be logged. Since this is a log file, not a topic,
`pipeline/ingestion/kafka_authorizer_audit_shipper.py` (its own always-on service,
`kafka-audit-shipper`, sharing a `kafka-logs` volume with the `kafka` service) tails it, parses
each line, and republishes it as JSON to the `kafka_authorizer_audit` topic — from there it
flows through the same pipeline shape as the other audit trails: mirrored to RustFS via
`sql/storage.sql`, bridged into ClickHouse by
`pipeline/processing/kafka_authorizer_audit_to_clickhouse_job.py`. Only tails from the current
end of file on startup (no backlog replay), matching this platform's live-feed model rather
than an exactly-once log-shipping guarantee.

**Flink job metrics**: `docker/flink/metrics-reporter/` (a tiny Maven project, compiled in the
Flink Dockerfile's build stage) implements `FlinkMetricReporter` + `FlinkMetricReporterFactory`,
Flink's `MetricReporter`/`Scheduled`/`MetricReporterFactory` SPI, loaded on both `jobmanager` and
`taskmanager` via `metrics.reporters: prom,kafka` in their `FLINK_PROPERTIES`
(`docker-compose.yml`). "Job-level" is "query-level" here: every SQL statement submitted
(streaming pipeline jobs, PyFlink bridge jobs, ad-hoc queries through the SQL Gateway) becomes
its own distinct Flink job. Both reporters read the same job-scoped metric registrations —
`prom` is the stock `PrometheusReporterFactory` (scraped by the new `prometheus` service); `kafka`
is `FlinkMetricReporter`, which publishes one JSON row per job-scoped metric
(`job_id`/`job_name`/`metric_name`/`metric_value`/`report_time`) to the `flink_job_metrics` Kafka
topic on every `metrics.reporter.kafka.interval` (30s), bridged into ClickHouse by
`pipeline/processing/flink_job_metrics_to_clickhouse_job.py` — the persistent counterpart to the
Prometheus reporter's live view. Job-scope filtering (excluding per-task/per-operator/per-subtask
metrics) happens in `FlinkMetricReporter.notifyOfAddedMetric()` by inspecting the `MetricGroup`'s
own scope variables directly (keeping a metric only if it carries `<job_id>`/`<job_name>` and
none of `<task_name>`/`<task_id>`/`<task_attempt_id>`/`<subtask_index>`/`<operator_id>`/
`<operator_name>`) rather than relying solely on the generic
`metrics.reporter.<name>.filter.includes` config — that config matches on a "logical scope"
string pattern first, then a metric's name, then its type
(`<logical-scope-pattern>:<name-pattern>:<types>` — scope first, confirmed against
`DefaultMetricFilter.parse()` in Flink 1.20.5's own source, not assumed from docs), so it's set
(`jobmanager.job:*:*`) only as the sole available mechanism for the stock Prometheus reporter,
which has no custom code of ours to lean on. A custom `MetricReporter` was chosen over a service
that polls the JobManager REST API because Flink's own `Scheduled.report()` callback already
provides a genuine push on a fixed interval — polling would just be reimplementing that. Flink's
`ReporterSetup` calls `MetricReporter#open(MetricConfig)` right after
`MetricReporterFactory#createMetricReporter()` returns, for every reporter regardless of whether
it's configured via `class=` or `factory.class=` (confirmed the same way, by disassembling
`ReporterSetup.createReporterSetup()`), so the actual `KafkaProducer` setup lives in `open()`, not
the factory. `flink-metrics-prometheus` is already bundled in this Docker Hub image as a proper
Flink plugin at `/opt/flink/plugins/metrics-prometheus/` (checked directly, not assumed), so the
Dockerfile doesn't fetch or copy it — adding a second copy to `/opt/flink/lib/` (tried once, then
reverted) makes Flink log "Multiple implementations of the same MetricReporter were found in
'lib' and/or 'plugins'" and pick one ambiguously. Every `report()` call and `producer.send()` is
fire-and-forget, same reasoning as `HiveEventListener` — a Kafka outage must never slow down or
fail a running Flink job.

**Grafana "Flink job metrics" dashboard, generic health view**: auto-provisioned
(`docker/grafana/provisioning/`) alongside the Prometheus datasource, with two layers.
`docker/grafana/provisioning/dashboards/flink-job-metrics.json`'s bottom half is one line-chart
panel per raw metric (uptime, restarts, checkpoint stats, ...), one line per `job_name` — never
hardcoded, so it tracks whatever pipelines happen to exist. On top of that, a cluster-wide summary
(a gauge for an overall 0-100 health score, a pie chart of healthy vs. unhealthy job counts, and a
`min(up{job="flink"})` stat panel) and three bar-gauge panels ranking every job side by side on
restart rate, checkpoint-failure ratio, and time-in-non-running-state fraction — the generic
"which query has a problem" and "is the cluster OK" views, deliberately using gauges/pie/bar-gauge
instead of more line charts or a table of raw numbers so the summary reads at a glance rather than
needing to be parsed. "Unhealthy" is defined as *any* of:
`increase(numRestarts[15m]) > 0`, `numberOfFailedCheckpoints / totalNumberOfCheckpoints > 5%`, or
`(downtime + restartingTime + failingTime) / uptime > 2%` — ratios/rates over the raw cumulative
counters, since a cumulative "numRestarts = 3" can't tell you whether that happened just now or
three days ago. Every `sum()`/`count()` rolling these up uses `> bool` comparisons specifically
so an all-healthy cluster returns `0`, not an empty result — a bare `>` filters out non-matching
series, which would make the health-score gauge and pie chart render blank instead of green. A
`$job_name` template variable (multi-select, `label_values(...)`, defaults to all) filters the
detail panels below the summary for drill-down. **Known blind spot, deliberately not solved
here**: none of this can see a job stuck in `CREATED` from the task-slot-exhaustion gotcha above
— `flink_jobmanager_job_*` metrics only exist once a job reaches RUNNING, so a stuck query is
invisible rather than shown as unhealthy. Catching that would need the JobManager REST API's
`/overview` (`jobs-running` vs `slots-available`), which Prometheus can't scrape directly —
would need a JSON/Infinity-style Grafana datasource plugin, which isn't provisioned here.

**ClickHouse query/session audit trail**: unlike Hive Metastore and Kafka, ClickHouse has no
pluggable listener SPI at all — there's a long-standing open upstream issue asking for a general
plugin architecture that's never landed. The closest built-in equivalent is ClickHouse's own
family of "system log tables" (`system.query_log`, `system.session_log`, `system.part_log`, ...),
internal `MergeTree` tables the server writes to itself, turned on/off via `config.xml` rather
than code. `system.query_log` (every query: user, client, SQL text, duration, memory, exceptions)
is on by default; `system.session_log` (login/logout/auth-failure — ClickHouse's analog of the
Kafka Authorizer's "who did what, allowed or denied") ships commented out, turned on by
`docker/clickhouse/config.d/session_log.xml`. Since both are internal to ClickHouse already
(nothing external to bridge in, unlike Hive/Kafka), the flow runs the opposite direction: two
Kafka-engine tables + materialized views in `docker/clickhouse/init.sql`
(`clickhouse_query_audit_mv`, `clickhouse_session_audit_mv`) fire on every buffered flush of the
source system table (`flush_interval_milliseconds`, ~7.5s) and publish matching rows to Kafka as
JSONEachRow — ClickHouse's `Kafka` table engine is bidirectional, so `INSERT`s into it produce
rather than consume. From there it's the same pipeline shape as every other audit trail: mirrored
to RustFS via `sql/storage.sql`, bridged back into two plain `MergeTree` landing tables (also
named `clickhouse_query_audit`/`clickhouse_session_audit`, distinct from the Kafka-engine
producer tables) by `pipeline/processing/clickhouse_query_audit_to_clickhouse_job.py` and
`clickhouse_session_audit_to_clickhouse_job.py` — source and destination happen to be the same
ClickHouse instance, but the shape is identical to the Hive/Kafka trails. `databases`/`tables`
(both `Array(String)` in `system.query_log`) are comma-joined to `STRING` in the bridge job's
sink table only — Flink's generic JDBC connector writes through ClickHouse's MySQL wire-protocol
port, which can't carry ClickHouse array types; the Kafka-engine producer side and the RustFS
mirror still carry the real JSON arrays. `databases` and `tables` are themselves reserved words
in Flink SQL (same backtick-quoting need as `type`/`user`/`default` elsewhere in this file).

**Known operational gotchas** (all fixed once, worth knowing so they don't recur):
- ClickHouse's `docker-entrypoint-initdb.d/*.sql` (i.e. `docker/clickhouse/init.sql`) only runs
  on the container's first-ever startup against an empty `clickhouse-data` volume ("Database
  directory appears to contain a database; Skipping initialization" otherwise) — unlike the
  `sql-client` bootstrap, which re-applies its `CREATE TABLE IF NOT EXISTS` statements every
  restart. Schema changes to `init.sql` need applying by hand (`clickhouse-client`) against an
  already-initialized volume, or a full `docker compose down -v` to get a fresh one.
- `docker compose up --force-recreate <service>` can cascade through the dependency graph and
  recreate services you didn't name, including one-shot init containers. `scripts/init-topic.sh`
  used to unconditionally delete-then-recreate every Kafka topic on every run — since Kafka has
  no persistent volume, an unexpected rerun silently wiped all data. It's now idempotent (skips
  existing topics; pass `--reset` for the old wipe behavior).
- The Flink cluster runs 40 task slots against a handful of permanently-running pipeline jobs.
  Every ad-hoc Flink SQL query (via the query editor or SQL Gateway) starts a real job that holds
  a slot until it finishes — if slots run out, new queries hang in `CREATED` state forever with no
  error.
- `default` is a reserved keyword in Flink SQL and needs backtick-quoting as an identifier (e.g.
  `` `hive_catalog`.`default`.`wikipedia_edits` ``) — easy to hit since the Hive catalog's
  database is literally named `default`. The Wikipedia payload itself also has fields named
  `type`, `user`, and `new` that need backtick-quoting for the same reason.
- `SHOW TABLES FROM catalog.database` is invalid Flink SQL syntax — `FROM` only accepts a single
  identifier. Switch catalogs with `USE CATALOG` first, then `SHOW TABLES FROM <database>`.
- The Wikimedia stream sends synthetic `meta.domain == "canary"` events for health-checking the
  pipeline itself — `wikimedia_producer.py` filters these out before publishing to Kafka, or
  they'd show up as fake "edits" from nowhere.

## Repo layout

See the "Project structure" section in `README.md` — kept there instead of duplicated here so
there's one source of truth.
