CREATE TABLE IF NOT EXISTS default.customer_segment_profile
(
    customer_id       String,
    full_name         String,
    gender            String,
    age               Nullable(Int32),
    region            String,
    preferred_channel String,
    loyalty_tier      String,
    loyalty_points    Nullable(Int32),
    signup_date       Nullable(Date),
    rfm_score         Nullable(Float64),
    clv_score         Nullable(Float64),
    clv_tier          String,
    segment_tags      Array(String) DEFAULT [],
    last_updated      DateTime64(3)
)
ENGINE = ReplacingMergeTree(last_updated)
ORDER BY customer_id;
