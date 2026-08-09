"""PyFlink Table API job: streams clickhouse_session_audit from Kafka into ClickHouse.

clickhouse_session_audit is published by the clickhouse_session_audit_mv materialized view
(docker/clickhouse/init.sql), which fires on every buffered flush of ClickHouse's own
system.session_log - every login/logout/auth-failure, from every client that touches ClickHouse.
system.session_log ships commented out in the stock image's config.xml; it's turned on by
docker/clickhouse/config.d/session_log.xml. This is ClickHouse's closest analog to the Kafka
Authorizer audit trail: "who did what, allowed or denied" rather than "what happened". Already
flat and correctly typed, so like the other audit bridge jobs there's no Flink SQL cast/
aggregation step upstream of this job.

Run inside the Flink cluster (jars for kafka/jdbc/mysql-connector-j already live in
/opt/flink/lib of the cdp-flink image):

    docker exec sql-client /opt/flink/bin/flink run -py /opt/pyflink_jobs/clickhouse_session_audit_to_clickhouse_job.py

flink-connector-jdbc (3.3.0-1.20) has no ClickHouse dialect, so this connects through
ClickHouse's built-in MySQL wire-protocol port (9004, enabled by default) using Flink's
MySQL dialect instead. The underlying data still goes into the real ClickHouse table.
"""
from pyflink.table import EnvironmentSettings, TableEnvironment

KAFKA_BOOTSTRAP_SERVERS = "kafka:9092"
CLICKHOUSE_JDBC_URL = "jdbc:mysql://clickhouse:9004/default"

SCHEMA = """
    event_time      TIMESTAMP(3),
    session_id      STRING,
    `type`          STRING,
    `user`          STRING,
    auth_type       STRING,
    client_address  STRING,
    client_port     INT,
    interface       STRING,
    client_hostname STRING,
    client_name     STRING,
    failure_reason  STRING
"""


def main():
    env_settings = EnvironmentSettings.in_streaming_mode()
    t_env = TableEnvironment.create(env_settings)

    t_env.execute_sql(f"""
        CREATE TABLE clickhouse_session_audit_src (
            {SCHEMA}
        ) WITH (
            'connector' = 'kafka',
            'topic' = 'clickhouse_session_audit',
            'properties.bootstrap.servers' = '{KAFKA_BOOTSTRAP_SERVERS}',
            'properties.group.id' = 'clickhouse-session-audit-to-clickhouse',
            'scan.startup.mode' = 'earliest-offset',
            'format' = 'json',
            'json.ignore-parse-errors' = 'true'
        )
    """)

    t_env.execute_sql(f"""
        CREATE TABLE clickhouse_session_audit_sink (
            {SCHEMA}
        ) WITH (
            'connector' = 'jdbc',
            'url' = '{CLICKHOUSE_JDBC_URL}',
            'username' = 'default',
            'password' = 'clickhouse',
            'table-name' = 'clickhouse_session_audit'
        )
    """)

    # No .wait() here: this INSERT is an unbounded streaming job, submitted via `flink run -d`
    # (detached). execute_sql() already returns once the job is running on the cluster -
    # .wait() would additionally block this driver process until the job terminates, which
    # for an infinite stream never happens, leaving the client (and the bootstrap script
    # waiting on it) hung indefinitely.
    t_env.execute_sql("""
        INSERT INTO clickhouse_session_audit_sink
        SELECT event_time, session_id, `type`, `user`, auth_type, client_address, client_port,
               interface, client_hostname, client_name, failure_reason
        FROM clickhouse_session_audit_src
    """)


if __name__ == "__main__":
    main()
