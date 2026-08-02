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
-- every event type - subject is a best-effort identifier, reflection-extracted by the
-- listener so new event types never need a schema change here. Pure append-only log, so a
-- plain MergeTree is enough - no replace/dedup semantics needed.
CREATE TABLE IF NOT EXISTS default.hive_metastore_audit
(
    event_type String,
    subject    Nullable(String),
    success    UInt8,
    event_time DateTime64(3)
)
ENGINE = MergeTree
ORDER BY event_time;
