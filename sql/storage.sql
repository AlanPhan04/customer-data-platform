SET execution.checkpointing.interval = 10s;
SET sql-client.execution.result-mode = TABLEAU;

CREATE CATALOG hive_catalog WITH (
  'type' = 'hive',
  'default-database' = 'default',
  'hive-conf-dir' = '/opt/hive/conf'
);

USE CATALOG hive_catalog;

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
    meta ROW<domain STRING, dt STRING, `stream` STRING>
) WITH (
    'connector' = 'kafka',
    'topic' = 'wikipedia_edits',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-wikipedia-edits-raw',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true'
);

-- ==================== Raw mirror into RustFS (s3a://raw/...) via the Hive catalog ====================

CREATE TABLE IF NOT EXISTS wikipedia_edits_raw (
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
    meta ROW<domain STRING, dt STRING, `stream` STRING>
) WITH (
  'connector' = 'filesystem',
  'path' = 's3a://raw/wikipedia_edits',
  'format' = 'json',
  'sink.partition-commit.trigger' = 'process-time',
  'sink.partition-commit.policy.kind' = 'metastore,success-file',
  'sink.partition-commit.delay' = '0s',
  'sink.rolling-policy.rollover-interval' = '5s',
  'sink.rolling-policy.check-interval' = '2s',
  'sink.rolling-policy.file-size' = '128kb',
  'sink.rolling-policy.inactivity-interval' = '5s',
  'auto-compaction' = 'false'
);

-- 1. wikipedia_edits -> wikipedia_edits_raw
INSERT INTO wikipedia_edits_raw
SELECT * FROM wikipedia_edits;
