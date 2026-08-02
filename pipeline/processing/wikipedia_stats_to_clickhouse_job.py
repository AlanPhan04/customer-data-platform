"""PyFlink Table API job: streams wikipedia_edit_stats from Kafka into ClickHouse.

This is the one hop nothing else in the pipeline covers - Flink SQL builds
wikipedia_edit_stats as a 1-minute windowed aggregation over the live Wikipedia edit
feed (see sql/insert.sql), and this job bridges it into ClickHouse so Superset has
something to query.

Run inside the Flink cluster (jars for kafka/jdbc/mysql-connector-j already live in
/opt/flink/lib of the cdp-flink image):

    docker exec sql-client /opt/flink/bin/flink run -py /opt/pyflink_jobs/wikipedia_stats_to_clickhouse_job.py

flink-connector-jdbc (3.3.0-1.20) has no ClickHouse dialect, so this connects through
ClickHouse's built-in MySQL wire-protocol port (9004, enabled by default) using Flink's
MySQL dialect instead. The underlying data still goes into the real ClickHouse table.
"""
from pyflink.table import EnvironmentSettings, TableEnvironment

KAFKA_BOOTSTRAP_SERVERS = "kafka:9092"
CLICKHOUSE_JDBC_URL = "jdbc:mysql://clickhouse:9004/default"


def main():
    env_settings = EnvironmentSettings.in_streaming_mode()
    t_env = TableEnvironment.create(env_settings)

    t_env.execute_sql(f"""
        CREATE TABLE wikipedia_edit_stats_src (
            wiki             STRING,
            window_start     TIMESTAMP(3),
            window_end       TIMESTAMP(3),
            edit_count       BIGINT,
            bot_edit_count   BIGINT,
            human_edit_count BIGINT,
            unique_editors   BIGINT,
            avg_byte_delta   DOUBLE,
            last_updated     TIMESTAMP(3)
        ) WITH (
            'connector' = 'kafka',
            'topic' = 'wikipedia_edit_stats',
            'properties.bootstrap.servers' = '{KAFKA_BOOTSTRAP_SERVERS}',
            'properties.group.id' = 'wikipedia-stats-to-clickhouse',
            'scan.startup.mode' = 'earliest-offset',
            'format' = 'json',
            'json.ignore-parse-errors' = 'true',
            'json.timestamp-format.standard' = 'ISO-8601'
        )
    """)

    t_env.execute_sql(f"""
        CREATE TABLE wikipedia_edit_stats_sink (
            wiki             STRING,
            window_start     TIMESTAMP(3),
            window_end       TIMESTAMP(3),
            edit_count       BIGINT,
            bot_edit_count   BIGINT,
            human_edit_count BIGINT,
            unique_editors   BIGINT,
            avg_byte_delta   DOUBLE,
            last_updated     TIMESTAMP(3)
        ) WITH (
            'connector' = 'jdbc',
            'url' = '{CLICKHOUSE_JDBC_URL}',
            'username' = 'default',
            'password' = 'clickhouse',
            'table-name' = 'wikipedia_edit_stats'
        )
    """)

    # No .wait() here: this INSERT is an unbounded streaming job, submitted via `flink run -d`
    # (detached). execute_sql() already returns once the job is running on the cluster -
    # .wait() would additionally block this driver process until the job terminates, which
    # for an infinite stream never happens, leaving the client (and the bootstrap script
    # waiting on it) hung indefinitely.
    t_env.execute_sql("""
        INSERT INTO wikipedia_edit_stats_sink
        SELECT
            wiki, window_start, window_end, edit_count, bot_edit_count,
            human_edit_count, unique_editors, avg_byte_delta, last_updated
        FROM wikipedia_edit_stats_src
    """)


if __name__ == "__main__":
    main()
