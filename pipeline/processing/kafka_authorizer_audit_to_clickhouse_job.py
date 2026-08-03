"""PyFlink Table API job: streams kafka_authorizer_audit from Kafka into ClickHouse.

kafka_authorizer_audit is published by kafka_authorizer_audit_shipper.py
(pipeline/ingestion/), which tails kafka-authorizer.log - the log Kafka's own built-in
Authorizer writes for every broker request (produce, fetch, describe, create-topic, consumer
group joins, ...), from every client, not just wikimedia_producer.py. Already flat and
correctly typed, so like the other audit bridge jobs there's no Flink SQL cast/aggregation step
upstream of this job - it reads the bronze Kafka topic directly and bridges it into ClickHouse
so the broker-wide audit trail is queryable there too.

Run inside the Flink cluster (jars for kafka/jdbc/mysql-connector-j already live in
/opt/flink/lib of the cdp-flink image):

    docker exec sql-client /opt/flink/bin/flink run -py /opt/pyflink_jobs/kafka_authorizer_audit_to_clickhouse_job.py

flink-connector-jdbc (3.3.0-1.20) has no ClickHouse dialect, so this connects through
ClickHouse's built-in MySQL wire-protocol port (9004, enabled by default) using Flink's
MySQL dialect instead. The underlying data still goes into the real ClickHouse table.
"""
from pyflink.table import EnvironmentSettings, TableEnvironment

KAFKA_BOOTSTRAP_SERVERS = "kafka:9092"
CLICKHOUSE_JDBC_URL = "jdbc:mysql://clickhouse:9004/default"

SCHEMA = """
    principal             STRING,
    decision              STRING,
    operation             STRING,
    host                  STRING,
    resource_type         STRING,
    resource_pattern_type STRING,
    resource_name         STRING,
    request_type          STRING,
    resource_ref_count    INT,
    rule                  STRING,
    event_time            TIMESTAMP(3)
"""


def main():
    env_settings = EnvironmentSettings.in_streaming_mode()
    t_env = TableEnvironment.create(env_settings)

    t_env.execute_sql(f"""
        CREATE TABLE kafka_authorizer_audit_src (
            {SCHEMA}
        ) WITH (
            'connector' = 'kafka',
            'topic' = 'kafka_authorizer_audit',
            'properties.bootstrap.servers' = '{KAFKA_BOOTSTRAP_SERVERS}',
            'properties.group.id' = 'kafka-authorizer-audit-to-clickhouse',
            'scan.startup.mode' = 'earliest-offset',
            'format' = 'json',
            'json.ignore-parse-errors' = 'true',
            'json.timestamp-format.standard' = 'ISO-8601'
        )
    """)

    t_env.execute_sql(f"""
        CREATE TABLE kafka_authorizer_audit_sink (
            {SCHEMA}
        ) WITH (
            'connector' = 'jdbc',
            'url' = '{CLICKHOUSE_JDBC_URL}',
            'username' = 'default',
            'password' = 'clickhouse',
            'table-name' = 'kafka_authorizer_audit'
        )
    """)

    # No .wait() here: this INSERT is an unbounded streaming job, submitted via `flink run -d`
    # (detached). execute_sql() already returns once the job is running on the cluster -
    # .wait() would additionally block this driver process until the job terminates, which
    # for an infinite stream never happens, leaving the client (and the bootstrap script
    # waiting on it) hung indefinitely.
    t_env.execute_sql("""
        INSERT INTO kafka_authorizer_audit_sink
        SELECT principal, decision, operation, host, resource_type, resource_pattern_type,
               resource_name, request_type, resource_ref_count, rule, event_time
        FROM kafka_authorizer_audit_src
    """)


if __name__ == "__main__":
    main()
