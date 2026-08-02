SET execution.checkpointing.interval = 10s;
SET sql-client.execution.result-mode = TABLEAU;

-- ==================== BRONZE (raw, as produced by wikimedia_producer.py) ====================
-- Shape matches the real Wikimedia EventStreams recentchange payload directly - this is a real
-- feed, not fabricated data, so there's nothing to invent here.

CREATE TABLE IF NOT EXISTS wikipedia_edits (
    id BIGINT,
    `type` STRING,
    namespace INT,
    title STRING,
    `comment` STRING,
    `user` STRING,
    bot BOOLEAN,
    minor BOOLEAN,
    wiki STRING,
    server_name STRING,
    length ROW<`old` INT, `new` INT>,
    -- meta.dt stays STRING, not TIMESTAMP: 'json.timestamp-format.standard' only applies to
    -- top-level TIMESTAMP columns, not ones nested inside a ROW - a nested TIMESTAMP here
    -- silently deserializes to NULL on every record. Parsed explicitly in sql/insert.sql instead.
    meta ROW<domain STRING, dt STRING, `stream` STRING>
) WITH (
    'connector' = 'kafka',
    'topic' = 'wikipedia_edits',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-wikipedia-edits-gold',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true'
);

-- ==================== GOLD (cleaned/typed/flattened, populated by sql/insert.sql) ====================

CREATE TABLE IF NOT EXISTS wikipedia_edits_gold (
    id BIGINT,
    edit_type STRING,
    namespace INT,
    title STRING,
    editor STRING,
    is_bot BOOLEAN,
    is_minor BOOLEAN,
    wiki STRING,
    domain STRING,
    byte_delta INT,
    event_time TIMESTAMP(3),
    WATERMARK FOR event_time AS event_time - INTERVAL '5' SECOND
) WITH (
    'connector' = 'kafka',
    'topic' = 'wikipedia_edits_gold',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-wikipedia-edit-stats-agg',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true',
    'json.timestamp-format.standard' = 'ISO-8601'
);

-- ==================== EDIT STATS (1-minute windowed aggregation, populated by sql/insert.sql) ====================

CREATE TABLE IF NOT EXISTS wikipedia_edit_stats (
    wiki STRING,
    window_start TIMESTAMP(3),
    window_end TIMESTAMP(3),
    edit_count BIGINT,
    bot_edit_count BIGINT,
    human_edit_count BIGINT,
    unique_editors BIGINT,
    avg_byte_delta DOUBLE,
    last_updated TIMESTAMP(3)
) WITH (
    'connector' = 'kafka',
    'topic' = 'wikipedia_edit_stats',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-wikipedia-edit-stats',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true',
    'json.timestamp-format.standard' = 'ISO-8601'
);
