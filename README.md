# Customer Data Platform

A real-time customer data platform built on the modern open-source streaming stack: **Kafka →
Flink → ClickHouse**, with an **S3-compatible data lake**, a **Hive-backed catalog**, and a
**Superset** BI layer on top — all wired together and reproducible with one command.

![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![Kafka](https://img.shields.io/badge/Kafka-4.3.1-231F20?logo=apachekafka&logoColor=white)
![Flink](https://img.shields.io/badge/Flink-1.20.5-E6526F?logo=apacheflink&logoColor=white)
![ClickHouse](https://img.shields.io/badge/ClickHouse-latest-FFCC01?logo=clickhouse&logoColor=black)
![Superset](https://img.shields.io/badge/Superset-6.1.0-20A6C9?logo=apachesuperset&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.9+-3776AB?logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-yellow.svg)

## What this is

Fake customer/product/behavior events get generated, published to Kafka, cleaned and joined by
Flink SQL, mirrored into a raw data lake, bridged into ClickHouse by a PyFlink job, and made
queryable from a BI dashboard — a complete, working sketch of a CDP pipeline you can stand up
locally and poke at.

## Architecture

```mermaid
flowchart LR
    GEN["fmcg_data.py<br/>(fake data generator)"] --> PROD["kafka_producer.py"]
    PROD --> BRONZE[("Kafka<br/>bronze topics")]

    subgraph Flink["Flink 1.20.5 cluster"]
        SQL["Flink SQL<br/>cast/clean + 4-way join"]
        PY["PyFlink job<br/>segment_to_clickhouse_job.py"]
    end

    BRONZE --> SQL
    SQL --> GOLD[("Kafka<br/>gold topics")]
    SQL --> SEG[("Kafka<br/>customer_segment_profile")]
    SQL -.mirrors raw data.-> RUSTFS[("RustFS<br/>S3-compatible lake")]
    HIVE["Hive Metastore"] -.catalog.-> RUSTFS

    SEG --> PY --> CH[("ClickHouse")]
    CH --> SS["Superset<br/>dashboards"]
    QE["Query Editor<br/>(web UI)"] -.-> GW["Flink SQL Gateway"] -.-> Flink
    QE -.-> CH
    CB["CloudBeaver"] -.-> CH
```

**The pipeline, in order:**

1. `pipeline/generator/fmcg_data.py` generates realistic fake customers, products, purchases, and
   behavior events into `data/raw/*.json`.
2. `pipeline/ingestion/kafka_producer.py` publishes them into Kafka **bronze** topics.
3. Flink SQL casts/cleans bronze data into typed **gold** topics, joins profile + loyalty + RFM +
   CLV into a single `customer_segment_profile` stream, and mirrors the raw bronze data into
   RustFS via a Hive Metastore-backed catalog.
4. A PyFlink job (`pipeline/processing/segment_to_clickhouse_job.py`) bridges
   `customer_segment_profile` into **ClickHouse**.
5. **Superset** queries ClickHouse for dashboards.

## Quick start

```bash
git clone <this-repo>
cd customer-data-platform
pip install -r requirements.txt

# Builds the custom images and brings up the whole stack. Kafka topics, the Flink SQL
# pipeline, the PyFlink→ClickHouse job, and Superset's ClickHouse connection are all
# provisioned automatically.
docker compose up -d --build

# Give it a minute to finish bootstrapping, then seed it with data:
python pipeline/generator/fmcg_data.py
python pipeline/ingestion/kafka_producer.py
```

That's it — open http://localhost:8088 (Superset, `admin` / `admin`) and query
`customer_segment_profile`, or explore the running pipelines at http://localhost:8081.

**Prerequisites:** Docker Desktop (engine running) and Python 3.9+.

<details>
<summary>Tearing down / starting fresh</summary>

```bash
docker compose down -v   # full reset, including data volumes
docker compose up -d --build
```

Kafka and ClickHouse have no persistent volumes by design (dev/demo simplicity), so a plain
`docker compose down` (no `-v`) followed by `up` loses topics/tables and needs the seed step
re-run; `stop` / `start` preserves everything.
</details>

## Services

| Service | URL | Notes |
|---|---|---|
| 🧭 Query Editor | http://localhost:8090 | Browser SQL editor for **both** Flink SQL and ClickHouse — see [below](#query-editor) |
| 🛢️ CloudBeaver | http://localhost:8979 | Existing tool (DBeaver's web edition), for ClickHouse only — see [below](#query-editor) |
| 🔗 Flink Web UI | http://localhost:8081 | Job status for the running SQL pipelines |
| 🔍 Flink SQL Gateway | http://localhost:8083 | REST endpoint the query editor (and anything else) submits Flink SQL through |
| 🪣 RustFS console | http://localhost:9001 | Raw data lake (S3-compatible) · `rustfsadmin` / `rustfsadmin` |
| 📊 ClickHouse HTTP | http://localhost:8123 | `customer_segment_profile` table · `default` / `clickhouse` |
| 📈 Superset | http://localhost:8088 | `admin` / `admin` — ClickHouse connection is pre-wired |
| Kafka | `localhost:9094` (host) / `kafka:9092` (containers) | KRaft mode, no ZooKeeper |
| Hive Metastore | `hive-metastore:9083` | Backs the Flink `hive_catalog` |

### Query Editor

A purpose-built web SQL editor at **http://localhost:8090** for both backends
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

It's deliberately not a generic client — it only knows these two backends, reusing the same
integration paths already proven elsewhere in the stack (the SQL Gateway REST API, and
ClickHouse's HTTP interface). **CloudBeaver** (http://localhost:8979) runs alongside it as an
actual existing tool, but only for ClickHouse: CloudBeaver Community Edition has no way to
register a brand-new custom JDBC driver without rebuilding it from source — verified by checking
its GraphQL API directly (no driver-creation mutation exists, and the built-in `generic:*`
drivers are compiled in, not user-addable). ClickHouse has a native driver, though, so CloudBeaver
works there with zero workarounds. It needs a one-time first-boot setup wizard (create an admin
login, ~30 seconds) — its `configurationMode` gate isn't skippable via env vars or config files
despite what its docs imply, also confirmed by testing directly against the image.

A couple of things worth knowing about the Flink side of the custom editor:
- **Flink sessions are stateful.** The editor keeps one long-lived Flink SQL Gateway session
  (auto-registering the `hive_catalog`, so pipeline tables are queryable immediately), so a
  `CREATE TABLE` in one query stays visible to later ones — but if the gateway restarts, hit
  "Reset Flink session" and re-run your `CREATE TABLE`. The schema browser uses its own separate,
  throwaway session so browsing never disturbs your query session's current catalog.
- **Ad-hoc Flink queries share task slots with the streaming pipeline.** Every Flink SQL query —
  even a `SELECT ... LIMIT 5` — starts a real job that holds a task slot until it finishes. The
  cluster runs 40 slots against 16 permanently-running pipeline jobs to leave headroom; if query
  results never arrive, check http://localhost:8081 for jobs stuck in `CREATED` (means no slots
  free) and cancel ones you don't need.
- **Names like `default` need backticks** (e.g. `` `hive_catalog`.`default`.`customer_profile` ``)
  — it's a reserved keyword in Flink SQL. The schema browser handles this for you automatically.

### Why a SQL Gateway instead of a notebook UI

Zeppelin — the obvious choice for a Flink SQL notebook — turned out to be a dead end: its latest
release (0.12.1) hard-codes Flink shim support only through 1.17 (confirmed by decompiling its
`FlinkShims` class), so it can't drive a 1.20.5 cluster. Flink ships its **own SQL Gateway** in
the exact same distribution as the cluster, so there's zero version-compatibility risk. The query
editor above talks to it over its
[REST API](https://nightlies.apache.org/flink/flink-docs-release-1.20/docs/dev/table/sql-gateway/rest/);
you can also submit SQL interactively with `docker exec -it sql-client /opt/flink/bin/sql-client.sh`.

## Project structure

```
docker-compose.yml            The whole stack
pipeline/
  generator/                  Fake data generation (fmcg_data.py + id helper)
  ingestion/                  Kafka producer
  processing/                 PyFlink job: Kafka -> ClickHouse bridge
sql/                          Flink SQL: bronze/gold/segment tables + streaming inserts
docker/
  flink/                      Custom Flink 1.20.5 image (PyFlink + connectors)
  flink-conf.yaml
  hive-metastore/             Custom Hive Metastore image (MySQL + S3 drivers baked in) + hive-conf/
  clickhouse/                 customer_segment_profile table DDL
  query-editor/                Web SQL editor (Flink SQL Gateway + ClickHouse)
scripts/                      Kafka topic setup, idempotent metastore init
tests/                        pytest unit tests
data/raw/                     Generated fake data (gitignored)
```

## Notable engineering decisions

- **RustFS, not MinIO.** MinIO's open-source edition was archived in April 2026 — no further free
  images are published. RustFS is an actively-maintained, Apache-2.0, drop-in S3-API replacement.
- **Flink 1.20.5, not the latest 2.x release.** At time of writing, Flink 2.3 has no
  `flink-connector-kafka` release yet, which would break the core pipeline. 1.20.5 is the newest
  release with a confirmed-working Kafka connector.
- **ClickHouse via its MySQL wire protocol, not JDBC.** `flink-connector-jdbc` has no ClickHouse
  dialect yet, so the PyFlink sink connects through ClickHouse's built-in MySQL-compatible port
  (9004) instead — see the comment in `pipeline/processing/segment_to_clickhouse_job.py`.

## Tests

```bash
pytest tests/
```

## License

[MIT](LICENSE)
