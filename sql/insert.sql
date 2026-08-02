SET execution.checkpointing.interval = 10s;
SET sql-client.execution.result-mode = TABLEAU;
SET table.exec.state.ttl = 1h;

-- init.sql's bronze/gold tables live in the default in-memory catalog. storage.sql switches
-- to hive_catalog; switch back so the INSERTs below resolve against the right tables.
USE CATALOG default_catalog;

-- ==================== bronze -> gold (cast/clean) ====================

INSERT INTO behavior_events_gold
SELECT
  event_id,
  customer_id,
  event_type,
  `timestamp`,
  product_id,
  device_type,
  channel,
  metadata
FROM behavior_events;

INSERT INTO purchase_events_gold
SELECT
  transaction_id,
  customer_id,
  `timestamp`,
  store_id,
  items,
  CAST(total_amount AS DOUBLE),
  payment_method
FROM purchase_events;

INSERT INTO customer_clv_gold
SELECT
  customer_id,
  CAST(clv_score AS DOUBLE),
  clv_tier,
  TO_TIMESTAMP(SUBSTRING(calculated_at, 1, 19)),
  model_version
FROM customer_clv;

INSERT INTO customer_profile_gold
SELECT
  customer_id,
  full_name,
  gender,
  CAST(dob AS DATE),
  region,
  CAST(signup_date AS DATE),
  preferred_channel
FROM customer_profile;

INSERT INTO customer_loyalty_gold
SELECT
  customer_id,
  tier,
  CAST(loyalty_points AS INT),
  CAST(joined_loyalty AS DATE)
FROM customer_loyalty;

INSERT INTO product_catalog_gold
SELECT
  product_id,
  product_name,
  brand,
  category,
  CAST(unit_price AS DOUBLE),
  CASE LOWER(is_active)
    WHEN 'true' THEN TRUE
    WHEN 'false' THEN FALSE
    ELSE NULL
  END
FROM product_catalog;

INSERT INTO customer_rfm_gold
SELECT
  customer_id,
  CAST(recency_days AS INT),
  CAST(frequency AS INT),
  CAST(monetary AS DOUBLE),
  CAST(score AS DOUBLE),
  TO_TIMESTAMP(SUBSTRING(calculated_at, 1, 19))
FROM customer_rfm;

-- ==================== gold -> customer_segment_profile (join) ====================

INSERT INTO customer_segment_profile
SELECT
    p.customer_id,
    p.full_name,
    p.gender,
    TIMESTAMPDIFF(YEAR, p.dob, CURRENT_DATE) AS age,
    p.region,
    p.preferred_channel,
    l.tier AS loyalty_tier,
    l.loyalty_points,
    p.signup_date,
    r.score AS rfm_score,
    c.clv_score,
    c.clv_tier,
    ARRAY[
        CASE WHEN r.score >= 4.5 THEN 'high_value' END,
        CASE WHEN c.clv_tier = 'High' THEN 'premium' END,
        CASE WHEN r.recency_days > 60 THEN 'at_risk' END
    ] AS segment_tags,
    CURRENT_TIMESTAMP AS last_updated
FROM customer_profile_gold p
    JOIN customer_loyalty_gold l ON p.customer_id = l.customer_id
    JOIN customer_rfm_gold r ON p.customer_id = r.customer_id
    JOIN customer_clv_gold c ON p.customer_id = c.customer_id;
