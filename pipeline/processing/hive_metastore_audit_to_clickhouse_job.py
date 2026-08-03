"""PyFlink Table API job: streams hive_metastore_audit from Kafka into ClickHouse.

hive_metastore_audit is published straight from the HiveEventListener
(docker/hive-metastore/audit-listener) on every Hive Metastore event - tables, databases,
partitions, functions, constraints, config changes, all in one homogeneous shape (event_type,
details, success, event_time). `details` is the event's full payload (every getter on the
event, JSON-encoded) rather than a boiled-down identifier. Already flat and correctly typed,
so unlike wikipedia_edit_stats there's no Flink SQL cast/aggregation step upstream of this job.
It reads the bronze Kafka topic directly and bridges it into ClickHouse so the audit trail is
queryable there too.

Run inside the Flink cluster (jars for kafka/jdbc/mysql-connector-j already live in
/opt/flink/lib of the cdp-flink image):

    docker exec sql-client /opt/flink/bin/flink run -py /opt/pyflink_jobs/hive_metastore_audit_to_clickhouse_job.py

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
        CREATE TABLE hive_metastore_audit_src (
            event_type STRING,
            details    STRING,
            success    BOOLEAN,
            event_time TIMESTAMP(3)
        ) WITH (
            'connector' = 'kafka',
            'topic' = 'hive_metastore_audit',
            'properties.bootstrap.servers' = '{KAFKA_BOOTSTRAP_SERVERS}',
            'properties.group.id' = 'hive-metastore-audit-to-clickhouse',
            'scan.startup.mode' = 'earliest-offset',
            'format' = 'json',
            'json.ignore-parse-errors' = 'true',
            'json.timestamp-format.standard' = 'ISO-8601'
        )
    """)

    t_env.execute_sql(f"""
        CREATE TABLE hive_metastore_audit_sink (
            event_type STRING,
            details    STRING,
            success    BOOLEAN,
            event_time TIMESTAMP(3)
        ) WITH (
            'connector' = 'jdbc',
            'url' = '{CLICKHOUSE_JDBC_URL}',
            'username' = 'default',
            'password' = 'clickhouse',
            'table-name' = 'hive_metastore_audit'
        )
    """)

    # No .wait() here: this INSERT is an unbounded streaming job, submitted via `flink run -d`
    # (detached). execute_sql() already returns once the job is running on the cluster -
    # .wait() would additionally block this driver process until the job terminates, which
    # for an infinite stream never happens, leaving the client (and the bootstrap script
    # waiting on it) hung indefinitely.
    t_env.execute_sql("""
        INSERT INTO hive_metastore_audit_sink
        SELECT event_type, details, success, event_time
        FROM hive_metastore_audit_src
    """)


if __name__ == "__main__":
    main()
