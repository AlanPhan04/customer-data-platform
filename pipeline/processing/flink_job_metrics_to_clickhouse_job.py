"""PyFlink Table API job: streams flink_job_metrics from Kafka into ClickHouse.

flink_job_metrics is published straight from FlinkMetricReporter (docker/flink/metrics-reporter)
on every metrics.reporter.kafka.interval - one row per job-scoped metric (job_id, job_name,
metric_name, metric_value, report_time). "Job-level" is "query-level" in this platform's terms:
every SQL statement submitted (streaming pipeline jobs, PyFlink bridge jobs, ad-hoc queries
through the SQL Gateway) becomes its own distinct Flink job, and this table - including its own
job's rows, since it registers job-scoped metrics like everything else - is the persistent
counterpart to the Prometheus reporter also enabled in docker-compose.yml. Already flat and
correctly typed, so unlike wikipedia_edit_stats there's no Flink SQL cast/aggregation step
upstream of this job.

Run inside the Flink cluster (jars for kafka/jdbc/mysql-connector-j already live in
/opt/flink/lib of the cdp-flink image):

    docker exec sql-client /opt/flink/bin/flink run -py /opt/pyflink_jobs/flink_job_metrics_to_clickhouse_job.py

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
        CREATE TABLE flink_job_metrics_src (
            job_id       STRING,
            job_name     STRING,
            metric_name  STRING,
            metric_value DOUBLE,
            report_time  TIMESTAMP(3)
        ) WITH (
            'connector' = 'kafka',
            'topic' = 'flink_job_metrics',
            'properties.bootstrap.servers' = '{KAFKA_BOOTSTRAP_SERVERS}',
            'properties.group.id' = 'flink-job-metrics-to-clickhouse',
            'scan.startup.mode' = 'earliest-offset',
            'format' = 'json',
            'json.ignore-parse-errors' = 'true',
            'json.timestamp-format.standard' = 'ISO-8601'
        )
    """)

    t_env.execute_sql(f"""
        CREATE TABLE flink_job_metrics_sink (
            job_id       STRING,
            job_name     STRING,
            metric_name  STRING,
            metric_value DOUBLE,
            report_time  TIMESTAMP(3)
        ) WITH (
            'connector' = 'jdbc',
            'url' = '{CLICKHOUSE_JDBC_URL}',
            'username' = 'default',
            'password' = 'clickhouse',
            'table-name' = 'flink_job_metrics'
        )
    """)

    # No .wait() here: this INSERT is an unbounded streaming job, submitted via `flink run -d`
    # (detached). execute_sql() already returns once the job is running on the cluster -
    # .wait() would additionally block this driver process until the job terminates, which
    # for an infinite stream never happens, leaving the client (and the bootstrap script
    # waiting on it) hung indefinitely.
    t_env.execute_sql("""
        INSERT INTO flink_job_metrics_sink
        SELECT job_id, job_name, metric_name, metric_value, report_time
        FROM flink_job_metrics_src
    """)


if __name__ == "__main__":
    main()
