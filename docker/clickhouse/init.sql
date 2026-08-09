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
