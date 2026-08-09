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

-- ==================== Hive Metastore audit trail (every event, full payload) ====================
-- Published by the KafkaAuditListener (docker/hive-metastore/audit-listener) on every event
-- Hive Metastore fires - tables, databases, partitions, functions, constraints, config
-- changes. One homogeneous shape for all of them: event_type (the event's Java class name),
-- details (the event's full payload - every getter on the event, including nested
-- Table/StorageDescriptor/Partition/... objects rendered via Thrift's own recursive
-- toString() - as a JSON-encoded string, not a boiled-down identifier), success, event_time.
-- Already flat and correctly typed by the listener itself, so there's no bronze->gold cast
-- step needed here - this bronze table is both mirrored to RustFS below and read directly by
-- the PyFlink->ClickHouse bridge job (pipeline/processing/hive_metastore_audit_to_clickhouse_job.py).

CREATE TABLE IF NOT EXISTS hive_metastore_audit (
    event_type STRING,
    details STRING,
    success BOOLEAN,
    event_time STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'hive_metastore_audit',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-hive-metastore-audit-raw',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.ignore-parse-errors' = 'true'
);

CREATE TABLE IF NOT EXISTS hive_metastore_audit_raw (
    event_type STRING,
    details STRING,
    success BOOLEAN,
    event_time STRING
) WITH (
  'connector' = 'filesystem',
  'path' = 's3a://raw/hive_metastore_audit',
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

-- ==================== Kafka Authorizer audit trail (every broker request) ====================
-- Kafka's own built-in per-operation audit mechanism - the pluggable Authorizer that every
-- broker request (produce, fetch, describe, create-topic, consumer group joins, ...) goes
-- through, from every client (not just wikimedia_producer.py - Flink jobs, Kafka UI,
-- everything). Kafka has no native "publish audit events to a topic" option though - the
-- Authorizer only logs decisions via kafka.authorizer.logger (docker/kafka/log4j2.yaml enables
-- it). kafka_authorizer_audit_shipper.py (pipeline/ingestion/) tails that log and republishes
-- it here, already flat and correctly typed, same as the other audit trails in this file.

CREATE TABLE IF NOT EXISTS kafka_authorizer_audit (
    principal STRING,
    decision STRING,
    operation STRING,
    host STRING,
    resource_type STRING,
    resource_pattern_type STRING,
    resource_name STRING,
    request_type STRING,
    resource_ref_count INT,
    rule STRING,
    event_time STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'kafka_authorizer_audit',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-kafka-authorizer-audit-raw',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.ignore-parse-errors' = 'true'
);

CREATE TABLE IF NOT EXISTS kafka_authorizer_audit_raw (
    principal STRING,
    decision STRING,
    operation STRING,
    host STRING,
    resource_type STRING,
    resource_pattern_type STRING,
    resource_name STRING,
    request_type STRING,
    resource_ref_count INT,
    rule STRING,
    event_time STRING
) WITH (
  'connector' = 'filesystem',
  'path' = 's3a://raw/kafka_authorizer_audit',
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

-- 2. hive_metastore_audit -> hive_metastore_audit_raw
INSERT INTO hive_metastore_audit_raw
SELECT * FROM hive_metastore_audit;

-- 3. kafka_authorizer_audit -> kafka_authorizer_audit_raw
INSERT INTO kafka_authorizer_audit_raw
SELECT * FROM kafka_authorizer_audit;
