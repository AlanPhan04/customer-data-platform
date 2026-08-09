"""PyFlink Table API job: streams clickhouse_query_audit from Kafka into ClickHouse.

clickhouse_query_audit is published by the clickhouse_query_audit_mv materialized view
(docker/clickhouse/init.sql), which fires on every buffered flush of ClickHouse's own
system.query_log - every query, from every client that touches ClickHouse (clickhouse-client,
Superset and the query editor over the MySQL protocol, and the PyFlink bridge jobs themselves).
ClickHouse has no pluggable listener SPI the way Hive Metastore does, so system.query_log is the
closest built-in equivalent. Already flat and correctly typed, so like the other audit bridge
jobs there's no Flink SQL cast/aggregation step upstream of this job - it reads the bronze Kafka
topic directly and bridges it into a separate ClickHouse table so the query-level audit trail is
queryable there too (source and destination happen to be the same ClickHouse instance, but the
pipeline shape is identical to the other audit trails).

Run inside the Flink cluster (jars for kafka/jdbc/mysql-connector-j already live in
/opt/flink/lib of the cdp-flink image):

    docker exec sql-client /opt/flink/bin/flink run -py /opt/pyflink_jobs/clickhouse_query_audit_to_clickhouse_job.py

flink-connector-jdbc (3.3.0-1.20) has no ClickHouse dialect, so this connects through
ClickHouse's built-in MySQL wire-protocol port (9004, enabled by default) using Flink's
MySQL dialect instead. The underlying data still goes into the real ClickHouse table.
"""
from pyflink.table import EnvironmentSettings, TableEnvironment

KAFKA_BOOTSTRAP_SERVERS = "kafka:9092"
CLICKHOUSE_JDBC_URL = "jdbc:mysql://clickhouse:9004/default"

SCHEMA = """
    event_time        TIMESTAMP(3),
    query_id          STRING,
    `type`            STRING,
    `user`            STRING,
    client_address    STRING,
    client_port       INT,
    client_hostname   STRING,
    client_name       STRING,
    current_database  STRING,
    query             STRING,
    query_kind        STRING,
    `databases`       ARRAY<STRING>,
    `tables`          ARRAY<STRING>,
    query_duration_ms BIGINT,
    read_rows         BIGINT,
    read_bytes        BIGINT,
    result_rows       BIGINT,
    memory_usage      BIGINT,
    exception_code    INT,
    exception         STRING
"""


def main():
    env_settings = EnvironmentSettings.in_streaming_mode()
    t_env = TableEnvironment.create(env_settings)

    t_env.execute_sql(f"""
        CREATE TABLE clickhouse_query_audit_src (
            {SCHEMA}
        ) WITH (
            'connector' = 'kafka',
            'topic' = 'clickhouse_query_audit',
            'properties.bootstrap.servers' = '{KAFKA_BOOTSTRAP_SERVERS}',
            'properties.group.id' = 'clickhouse-query-audit-to-clickhouse',
            'scan.startup.mode' = 'earliest-offset',
            'format' = 'json',
            'json.ignore-parse-errors' = 'true'
        )
    """)

    # ARRAY<STRING> has no JDBC/ClickHouse-MySQL-protocol equivalent Flink can write through this
    # dialect, so databases/tables are flattened to a delimited STRING for the sink side only -
    # the source table above still parses the real JSON arrays.
    t_env.execute_sql(f"""
        CREATE TABLE clickhouse_query_audit_sink (
            event_time        TIMESTAMP(3),
            query_id          STRING,
            `type`            STRING,
            `user`            STRING,
            client_address    STRING,
            client_port       INT,
            client_hostname   STRING,
            client_name       STRING,
            current_database  STRING,
            query             STRING,
            query_kind        STRING,
            `databases`       STRING,
            `tables`          STRING,
            query_duration_ms BIGINT,
            read_rows         BIGINT,
            read_bytes        BIGINT,
            result_rows       BIGINT,
            memory_usage      BIGINT,
            exception_code    INT,
            exception         STRING
        ) WITH (
            'connector' = 'jdbc',
            'url' = '{CLICKHOUSE_JDBC_URL}',
            'username' = 'default',
            'password' = 'clickhouse',
            'table-name' = 'clickhouse_query_audit'
        )
    """)

    # No .wait() here: this INSERT is an unbounded streaming job, submitted via `flink run -d`
    # (detached). execute_sql() already returns once the job is running on the cluster -
    # .wait() would additionally block this driver process until the job terminates, which
    # for an infinite stream never happens, leaving the client (and the bootstrap script
    # waiting on it) hung indefinitely.
    t_env.execute_sql("""
        INSERT INTO clickhouse_query_audit_sink
        SELECT event_time, query_id, `type`, `user`, client_address, client_port,
               client_hostname, client_name, current_database, query, query_kind,
               array_join(`databases`, ','), array_join(`tables`, ','),
               query_duration_ms, read_rows, read_bytes, result_rows, memory_usage,
               exception_code, exception
        FROM clickhouse_query_audit_src
    """)


if __name__ == "__main__":
    main()
