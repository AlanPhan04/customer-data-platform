"""PyFlink Table API job: streams customer_segment_profile from Kafka into ClickHouse.

This is the one hop nothing else in the pipeline covers - Flink SQL builds
customer_segment_profile (see sql/insert.sql), and this job bridges it into
ClickHouse so Superset has something to query.

Run inside the Flink cluster (jars for kafka/jdbc/mysql-connector-j already live in
/opt/flink/lib of the cdp-flink image):

    docker exec sql-client /opt/flink/bin/flink run -py /opt/pyflink_jobs/segment_to_clickhouse_job.py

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
        CREATE TABLE customer_segment_profile_src (
            customer_id       STRING,
            full_name         STRING,
            gender            STRING,
            age               INT,
            region            STRING,
            preferred_channel STRING,
            loyalty_tier      STRING,
            loyalty_points    INT,
            signup_date       DATE,
            rfm_score         DOUBLE,
            clv_score         DOUBLE,
            clv_tier          STRING,
            segment_tags      ARRAY<STRING>,
            last_updated      TIMESTAMP(3)
        ) WITH (
            'connector' = 'kafka',
            'topic' = 'customer_segment_profile',
            'properties.bootstrap.servers' = '{KAFKA_BOOTSTRAP_SERVERS}',
            'properties.group.id' = 'segment-to-clickhouse',
            'scan.startup.mode' = 'earliest-offset',
            'format' = 'json',
            'json.ignore-parse-errors' = 'true',
            'json.timestamp-format.standard' = 'SQL'
        )
    """)

    t_env.execute_sql(f"""
        CREATE TABLE customer_segment_profile_sink (
            customer_id       STRING,
            full_name         STRING,
            gender            STRING,
            age               INT,
            region            STRING,
            preferred_channel STRING,
            loyalty_tier      STRING,
            loyalty_points    INT,
            signup_date       DATE,
            rfm_score         DOUBLE,
            clv_score         DOUBLE,
            clv_tier          STRING,
            last_updated      TIMESTAMP(3)
        ) WITH (
            'connector' = 'jdbc',
            'url' = '{CLICKHOUSE_JDBC_URL}',
            'username' = 'default',
            'password' = 'clickhouse',
            'table-name' = 'customer_segment_profile'
        )
    """)

    # segment_tags (ARRAY<STRING>) is dropped here: the generic JDBC connector doesn't
    # support Flink ARRAY types, and ClickHouse's own dedicated connector isn't part of
    # this build. Everything else flows through untouched.
    t_env.execute_sql("""
        INSERT INTO customer_segment_profile_sink
        SELECT
            customer_id, full_name, gender, age, region, preferred_channel,
            loyalty_tier, loyalty_points, signup_date, rfm_score, clv_score, clv_tier,
            last_updated
        FROM customer_segment_profile_src
    """).wait()


if __name__ == "__main__":
    main()
