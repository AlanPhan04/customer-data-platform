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
