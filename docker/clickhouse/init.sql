CREATE TABLE IF NOT EXISTS default.wikipedia_edit_stats
(
    wiki             String,
    window_start     DateTime64(3),
    window_end       DateTime64(3),
    edit_count       Int64,
    bot_edit_count   Int64,
    human_edit_count Int64,
    unique_editors   Int64,
    avg_byte_delta   Nullable(Float64),
    last_updated     DateTime64(3)
)
ENGINE = ReplacingMergeTree(last_updated)
ORDER BY (wiki, window_start);

-- Hive Metastore audit trail: every event Hive Metastore fires (tables, databases,
-- partitions, functions, constraints, config changes), published by the KafkaAuditListener
-- (docker/hive-metastore/audit-listener) and bridged in by
-- pipeline/processing/hive_metastore_audit_to_clickhouse_job.py. One homogeneous shape for
-- every event type - details is the event's full payload (every getter on the event, nested
-- Table/StorageDescriptor/Partition/... objects included via Thrift's own recursive
-- toString()) as a JSON string, reflection-extracted by the listener so new event types never
-- need a schema change here. Pure append-only log, so a plain MergeTree is enough - no
-- replace/dedup semantics needed.
CREATE TABLE IF NOT EXISTS default.hive_metastore_audit
(
    event_type String,
    details    Nullable(String),
    success    UInt8,
    event_time DateTime64(3)
)
ENGINE = MergeTree
ORDER BY event_time;

-- Kafka Authorizer audit trail: every broker request (produce, fetch, describe, create-topic,
-- consumer group joins, ...), from every client - Kafka's own built-in per-operation audit
-- mechanism (the pluggable Authorizer), tailed from kafka-authorizer.log by
-- kafka_authorizer_audit_shipper.py and bridged in by
-- pipeline/processing/kafka_authorizer_audit_to_clickhouse_job.py. There's no SASL in this
-- stack, so principal is always User:ANONYMOUS - host is the closest available "who".
-- Pure append-only log, same reasoning as hive_metastore_audit above.
CREATE TABLE IF NOT EXISTS default.kafka_authorizer_audit
(
    principal             String,
    decision              String,
    operation             String,
    host                  String,
    resource_type         String,
    resource_pattern_type String,
    resource_name         String,
    request_type          String,
    resource_ref_count    Int32,
    rule                  Nullable(String),
    event_time            DateTime64(3)
)
ENGINE = MergeTree
ORDER BY event_time;

-- Flink job-level metrics: the persistent counterpart to the Prometheus reporter also enabled
-- in docker-compose.yml (metrics.reporter.prom.*) - both read the same job-scoped metric
-- registrations, published by docker/flink/metrics-reporter/ (FlinkMetricReporter) on every
-- metrics.reporter.kafka.interval. "Job-level" is "query-level" in this platform's terms: every
-- SQL statement submitted (streaming pipeline jobs, PyFlink bridge jobs, ad-hoc queries through
-- the SQL Gateway) becomes its own distinct Flink job. One row per metric per report - Counters/
-- Gauges/Meters emit one row, Histograms expand into _mean/_min/_max/_p50/_p95/_p99 rows. Pure
-- append-only log, same reasoning as the two audit tables above.
CREATE TABLE IF NOT EXISTS default.flink_job_metrics
(
    job_id       String,
    job_name     String,
    metric_name  String,
    metric_value Float64,
    report_time  DateTime64(3)
)
ENGINE = MergeTree
ORDER BY (job_name, metric_name, report_time);

-- ClickHouse query/session audit trail: unlike the three tables above, the source here isn't an
-- external system bridged in - it's ClickHouse's own built-in system.query_log/system.session_log
-- (every query and every login/logout/auth-failure, from every client: clickhouse-client,
-- Superset and the query editor over the MySQL protocol, and the PyFlink bridge jobs
-- themselves). ClickHouse has no pluggable listener SPI the way Hive Metastore does, so instead
-- these two Kafka-engine tables + materialized views are the producer side: the MV fires on
-- every buffered flush of the source system table (flush_interval_milliseconds, ~7.5s) and
-- writes matching rows out to Kafka as JSONEachRow. From there it's mirrored to RustFS via
-- sql/storage.sql and bridged back into the two MergeTree tables below by
-- pipeline/processing/clickhouse_query_audit_to_clickhouse_job.py and
-- clickhouse_session_audit_to_clickhouse_job.py, same shape as the other audit trails even
-- though source and destination are technically the same ClickHouse instance. session_log is
-- shipped commented out by default - see docker/clickhouse/config.d/session_log.xml.
CREATE TABLE IF NOT EXISTS default.clickhouse_query_audit_kafka
(
    event_time        DateTime,
    query_id          String,
    `type`            String,
    user              String,
    client_address    String,
    client_port       UInt16,
    client_hostname   String,
    client_name       String,
    current_database  String,
    query             String,
    query_kind        String,
    databases         Array(String),
    tables            Array(String),
    query_duration_ms UInt64,
    read_rows         UInt64,
    read_bytes        UInt64,
    result_rows       UInt64,
    memory_usage      UInt64,
    exception_code    Int32,
    exception         String
)
ENGINE = Kafka
SETTINGS
    kafka_broker_list = 'kafka:9092',
    kafka_topic_list = 'clickhouse_query_audit',
    kafka_group_name = 'clickhouse-query-audit-producer',
    kafka_format = 'JSONEachRow';

CREATE MATERIALIZED VIEW IF NOT EXISTS default.clickhouse_query_audit_mv TO default.clickhouse_query_audit_kafka AS
SELECT
    event_time,
    query_id,
    toString(type) AS type,
    user,
    toString(address) AS client_address,
    port AS client_port,
    client_hostname,
    client_name,
    current_database,
    query,
    query_kind,
    databases,
    tables,
    query_duration_ms,
    read_rows,
    read_bytes,
    result_rows,
    memory_usage,
    exception_code,
    exception
FROM system.query_log;

CREATE TABLE IF NOT EXISTS default.clickhouse_session_audit_kafka
(
    event_time      DateTime,
    session_id      String,
    `type`          String,
    user            String,
    auth_type       String,
    client_address  String,
    client_port     UInt16,
    interface       String,
    client_hostname String,
    client_name     String,
    failure_reason  String
)
ENGINE = Kafka
SETTINGS
    kafka_broker_list = 'kafka:9092',
    kafka_topic_list = 'clickhouse_session_audit',
    kafka_group_name = 'clickhouse-session-audit-producer',
    kafka_format = 'JSONEachRow';

CREATE MATERIALIZED VIEW IF NOT EXISTS default.clickhouse_session_audit_mv TO default.clickhouse_session_audit_kafka AS
SELECT
    event_time,
    session_id,
    toString(type) AS type,
    ifNull(user, '') AS user,
    ifNull(toString(auth_type), '') AS auth_type,
    toString(client_address) AS client_address,
    client_port,
    toString(interface) AS interface,
    client_hostname,
    client_name,
    failure_reason
FROM system.session_log;

-- Landing tables for the PyFlink bridge jobs - queryable from Superset/the query editor
-- alongside hive_metastore_audit/kafka_authorizer_audit/flink_job_metrics above. Pure
-- append-only log, same reasoning as those three.
CREATE TABLE IF NOT EXISTS default.clickhouse_query_audit
(
    event_time        DateTime64(3),
    query_id          String,
    `type`            String,
    user              String,
    client_address    String,
    client_port       UInt16,
    client_hostname   String,
    client_name       String,
    current_database  String,
    query             String,
    query_kind        String,
    -- Comma-joined, not Array(String): Flink's generic JDBC connector writes through
    -- ClickHouse's MySQL wire-protocol port, which can't carry ClickHouse array types.
    databases         String,
    tables            String,
    query_duration_ms UInt64,
    read_rows         UInt64,
    read_bytes        UInt64,
    result_rows       UInt64,
    memory_usage      UInt64,
    exception_code    Int32,
    exception         String
)
ENGINE = MergeTree
ORDER BY event_time;

CREATE TABLE IF NOT EXISTS default.clickhouse_session_audit
(
    event_time      DateTime64(3),
    session_id      String,
    `type`          String,
    user            String,
    auth_type       String,
    client_address  String,
    client_port     UInt16,
    interface       String,
    client_hostname String,
    client_name     String,
    failure_reason  String
)
ENGINE = MergeTree
ORDER BY event_time;
