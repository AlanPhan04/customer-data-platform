SET execution.checkpointing.interval = 10s;
SET sql-client.execution.result-mode = TABLEAU;

-- ==================== BRONZE (raw, as produced by kafka_producer.py) ====================

CREATE TABLE IF NOT EXISTS behavior_events (
    event_id STRING,
    customer_id STRING,
    event_type STRING,
    `timestamp` TIMESTAMP(3),
    product_id STRING,
    device_type STRING,
    channel STRING,
    metadata MAP<STRING, STRING>
)  WITH (
    'connector' = 'kafka',
    'topic' = 'behavior_events',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true',
    'json.timestamp-format.standard' = 'SQL'
);

CREATE TABLE IF NOT EXISTS purchase_events (
    transaction_id STRING,
    customer_id STRING,
    `timestamp` TIMESTAMP(3),
    store_id STRING,
    items ARRAY<ROW<product_id STRING, qty STRING, unit_price STRING>>,
    total_amount STRING,
    payment_method STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'purchase_events',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true',
    'json.timestamp-format.standard' = 'SQL'
);

CREATE TABLE IF NOT EXISTS customer_clv (
    customer_id STRING,
    clv_score STRING,
    clv_tier STRING,
    calculated_at STRING,
    model_version STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'customer_clv',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true'
);

CREATE TABLE IF NOT EXISTS customer_profile (
    customer_id STRING,
    full_name STRING,
    gender STRING,
    dob STRING,
    region STRING,
    signup_date STRING,
    preferred_channel STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'customer_profile',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true'
);

CREATE TABLE IF NOT EXISTS customer_loyalty (
    customer_id STRING,
    tier STRING,
    loyalty_points STRING,
    joined_loyalty STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'customer_loyalty',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true'
);

CREATE TABLE IF NOT EXISTS product_catalog (
    product_id STRING,
    product_name STRING,
    brand STRING,
    category STRING,
    unit_price STRING,
    is_active STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'product_catalog',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true'
);

CREATE TABLE IF NOT EXISTS customer_rfm (
    customer_id STRING,
    recency_days STRING,
    frequency STRING,
    monetary STRING,
    score STRING,
    calculated_at STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'customer_rfm',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true'
);

-- ==================== GOLD (cleaned/typed, populated by sql/insert.sql) ====================

CREATE TABLE IF NOT EXISTS behavior_events_gold (
    event_id STRING,
    customer_id STRING,
    event_type STRING,
    `timestamp` TIMESTAMP(3),
    product_id STRING,
    device_type STRING,
    channel STRING,
    metadata MAP<STRING, STRING>
)  WITH (
    'connector' = 'kafka',
    'topic' = 'behavior_events_gold',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true',
    'json.timestamp-format.standard' = 'SQL'
);

CREATE TABLE IF NOT EXISTS purchase_events_gold (
    transaction_id STRING,
    customer_id STRING,
    `timestamp` TIMESTAMP(3),
    store_id STRING,
    items ARRAY<ROW<product_id STRING, qty STRING, unit_price STRING>>,
    total_amount DOUBLE,
    payment_method STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'purchase_events_gold',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true',
    'json.timestamp-format.standard' = 'SQL'
);

CREATE TABLE IF NOT EXISTS customer_clv_gold (
    customer_id STRING,
    clv_score DOUBLE,
    clv_tier STRING,
    calculated_at TIMESTAMP(3),
    model_version STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'customer_clv_gold',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true',
    'json.timestamp-format.standard' = 'SQL'
);

CREATE TABLE IF NOT EXISTS customer_profile_gold (
    customer_id STRING,
    full_name STRING,
    gender STRING,
    dob DATE,
    region STRING,
    signup_date DATE,
    preferred_channel STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'customer_profile_gold',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true'
);

CREATE TABLE IF NOT EXISTS customer_loyalty_gold (
    customer_id STRING,
    tier STRING,
    loyalty_points INT,
    joined_loyalty DATE
) WITH (
    'connector' = 'kafka',
    'topic' = 'customer_loyalty_gold',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true'
);

CREATE TABLE IF NOT EXISTS product_catalog_gold (
    product_id STRING,
    product_name STRING,
    brand STRING,
    category STRING,
    unit_price DOUBLE,
    is_active BOOLEAN
) WITH (
    'connector' = 'kafka',
    'topic' = 'product_catalog_gold',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true'
);

CREATE TABLE IF NOT EXISTS customer_rfm_gold (
    customer_id STRING,
    recency_days INT,
    frequency INT,
    monetary DOUBLE,
    score DOUBLE,
    calculated_at TIMESTAMP(3)
) WITH (
    'connector' = 'kafka',
    'topic' = 'customer_rfm_gold',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true',
    'json.timestamp-format.standard' = 'SQL'
);

-- ==================== SEGMENT PROFILE (joined view, populated by sql/insert.sql) ====================

CREATE TABLE IF NOT EXISTS customer_segment_profile (
    customer_id STRING,
    full_name STRING,
    gender STRING,
    age INT,
    region STRING,
    preferred_channel STRING,
    loyalty_tier STRING,
    loyalty_points INT,
    signup_date DATE,
    rfm_score DOUBLE,
    clv_score DOUBLE,
    clv_tier STRING,
    segment_tags ARRAY<STRING>,
    last_updated TIMESTAMP(3)
) WITH (
    'connector' = 'kafka',
    'topic' = 'customer_segment_profile',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-sql-group',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.map-null-key.mode' = 'LITERAL',
    'json.ignore-parse-errors' = 'true',
    'json.timestamp-format.standard' = 'SQL'
);
