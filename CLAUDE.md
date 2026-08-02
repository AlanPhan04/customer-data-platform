# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A working Kafka → Flink → ClickHouse customer data platform, containerized end-to-end with
Docker Compose. Fake customer/product/behavior data is generated, published to Kafka, cleaned
and joined by Flink SQL, mirrored into an S3-compatible data lake (RustFS) via a Hive Metastore
catalog, bridged into ClickHouse by a PyFlink job, and made queryable from Superset and a
built-in web SQL editor. See `README.md` for the full architecture diagram and service list.

## Commands

```bash
# Bring up the whole stack (builds custom images, provisions Kafka topics, the Flink SQL
# pipeline, the PyFlink->ClickHouse job, and Superset's ClickHouse connection automatically)
docker compose up -d --build

# Seed it with fake data (run after the stack is healthy - bootstrap takes ~1-2 min)
python pipeline/generator/fmcg_data.py
python pipeline/ingestion/kafka_producer.py

# Full reset (Kafka and ClickHouse have no persistent volumes, so -v wipes their data too)
docker compose down -v
docker compose up -d --build

# Tests
pytest tests/
pytest tests/test_kafka_producer.py::test_produce_file_publishes_each_record  # single test
```

Rebuilding a single service after editing its Dockerfile/code (avoids `--build` recreating
unrelated running containers — `docker compose up -d --build <name>` alone still triggers a
wider rebuild in this compose file; build then up as two steps instead):

```bash
docker compose build query-editor && docker compose up -d query-editor
```

Bootstrap logs (bronze/gold table creation, streaming job submission) are on `sql-client`:

```bash
docker logs sql-client
```

Flink job status: http://localhost:8081. Every service's URL/credentials are in
`README.md`'s Services table.

## Architecture

**Pipeline flow**: `pipeline/generator/fmcg_data.py` (Faker-based, seeded) writes JSON to
`data/raw/*.json` → `pipeline/ingestion/kafka_producer.py` publishes it into Kafka **bronze**
topics → Flink SQL (`sql/init.sql`, `sql/storage.sql`, `sql/insert.sql`, run once by the
`sql-client` container's bootstrap script) casts bronze data into typed **gold** topics, joins
profile + loyalty + RFM + CLV into `customer_segment_profile`, and mirrors bronze data into
RustFS (`s3a://raw/...`) via a Hive Metastore-backed catalog →
`pipeline/processing/segment_to_clickhouse_job.py` (a PyFlink Table API job, submitted by the same
bootstrap script) bridges `customer_segment_profile` into ClickHouse → Superset and the query
editor read from ClickHouse.

**Why three SQL files**: `sql/init.sql` defines bronze/gold Kafka tables in Flink's default
in-memory catalog (lost on session end). `sql/storage.sql` creates the persistent Hive catalog
and its raw-mirror-to-RustFS tables. `sql/insert.sql` has the actual streaming
`INSERT INTO ... SELECT` statements. All three **must run in one `sql-client.sh` session** — the
in-memory catalog tables from `init.sql` don't exist in a fresh session, so splitting these into
separate `-f` invocations silently breaks everything downstream. The bootstrap `command:` in
`docker-compose.yml` concatenates them into one file before running.

**Docker image structure** (`docker/`): `flink/` builds a custom Flink 1.20.5 image with PyFlink
and the Kafka/Hive/JDBC connector jars, plus the raw Hadoop classpath the Hive connector needs
(it's shaded for Hive's own deps but not Hadoop itself — this is a real, easy-to-miss gap).
`hive-metastore/` bakes in the MySQL JDBC driver and hadoop-aws/aws-sdk (needed because
`fs.defaultFS` is `s3a://raw`). `query-editor/` is a small Flask app + vanilla-JS frontend, not a
generic SQL client — it only knows the Flink SQL Gateway (REST, session-based) and ClickHouse
(HTTP interface).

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
  only supports Flink through 1.17). CloudBeaver was tried for a unified editor and only works for
  ClickHouse — its Community Edition can't register a new custom JDBC driver without a
  from-source rebuild (verified via its GraphQL API: no driver-creation mutation exists).

**Known operational gotchas** (all fixed once, worth knowing so they don't recur):
- `docker compose up --force-recreate <service>` can cascade through the dependency graph and
  recreate services you didn't name, including one-shot init containers. `scripts/init-topic.sh`
  used to unconditionally delete-then-recreate every Kafka topic on every run — since Kafka has
  no persistent volume, an unexpected rerun silently wiped all data. It's now idempotent (skips
  existing topics; pass `--reset` for the old wipe behavior).
- The Flink cluster runs 40 task slots against 16 permanently-running pipeline jobs. Every ad-hoc
  Flink SQL query (via the query editor or SQL Gateway) starts a real job that holds a slot until
  it finishes — if slots run out, new queries hang in `CREATED` state forever with no error.
- `default` is a reserved keyword in Flink SQL and needs backtick-quoting as an identifier (e.g.
  `` `hive_catalog`.`default`.`customer_profile` ``) — easy to hit since the Hive catalog's
  database is literally named `default`.
- `SHOW TABLES FROM catalog.database` is invalid Flink SQL syntax — `FROM` only accepts a single
  identifier. Switch catalogs with `USE CATALOG` first, then `SHOW TABLES FROM <database>`.

## Repo layout

See the "Project structure" section in `README.md` — kept there instead of duplicated here so
there's one source of truth.
