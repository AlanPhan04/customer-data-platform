SET execution.checkpointing.interval = 10s;
SET sql-client.execution.result-mode = TABLEAU;
SET table.exec.state.ttl = 1h;

-- init.sql's bronze/gold tables live in the default in-memory catalog. storage.sql switches
-- to hive_catalog; switch back so the INSERTs below resolve against the right tables.
USE CATALOG default_catalog;

-- ==================== bronze -> gold (cast/clean/flatten) ====================

INSERT INTO wikipedia_edits_gold
SELECT
  id,
  `type`,
  namespace,
  title,
  `user`,
  bot,
  minor,
  wiki,
  meta.domain,
  length.`new` - length.`old`,
  TO_TIMESTAMP(REPLACE(REPLACE(meta.dt, 'T', ' '), 'Z', ''))
FROM wikipedia_edits
WHERE length.`old` IS NOT NULL AND length.`new` IS NOT NULL AND meta.dt IS NOT NULL;

-- ==================== gold -> wikipedia_edit_stats (1-minute windowed aggregation) ====================
-- A real streaming aggregation over the live edit feed, grouped by wiki: how many edits, how
-- many were bots vs humans, how many distinct editors, and the average size change per window.

INSERT INTO wikipedia_edit_stats
SELECT
    wiki,
    window_start,
    window_end,
    COUNT(*) AS edit_count,
    SUM(CASE WHEN is_bot THEN 1 ELSE 0 END) AS bot_edit_count,
    SUM(CASE WHEN is_bot THEN 0 ELSE 1 END) AS human_edit_count,
    COUNT(DISTINCT editor) AS unique_editors,
    AVG(CAST(byte_delta AS DOUBLE)) AS avg_byte_delta,
    CURRENT_TIMESTAMP AS last_updated
FROM TABLE(
    TUMBLE(TABLE wikipedia_edits_gold, DESCRIPTOR(event_time), INTERVAL '1' MINUTE)
)
GROUP BY wiki, window_start, window_end;
