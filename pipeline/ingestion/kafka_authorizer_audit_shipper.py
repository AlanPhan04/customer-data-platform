"""Ships Kafka's own built-in Authorizer audit log into a Kafka topic.

Kafka has no native "publish audit events to a topic" option - its per-operation audit trail
is the pluggable Authorizer, which every broker request (produce, fetch, describe,
create-topic, consumer group joins, ...) goes through, and which logs each decision via
kafka.authorizer.logger (docker/kafka/log4j2.yaml enables it and bumps it to DEBUG - see that
file for why). That's a log file (kafka-authorizer.log, shared with this container through the
kafka-logs volume - see docker-compose.yml), not a queryable stream, so this tails it, parses
each line, and republishes it as JSON to the kafka_authorizer_audit topic - the same
lake/warehouse path as every other audit trail in this platform
(sql/storage.sql, pipeline/processing/kafka_authorizer_audit_to_clickhouse_job.py).

Unlike the Hive Metastore and per-record producer audit trails, this is broker-wide: it covers
every client and every topic (all Flink jobs, both producers, Kafka UI, everything), not just
wikipedia_edits, because the Authorizer sits in front of every request the broker handles.

Only ever forwards new lines (tails from the current end of file on startup, like
wikimedia_producer.py only forwards live edits) - there's no backlog replay, matching this
platform's "live feed" model rather than an exactly-once log-shipping guarantee.
"""
import json
import os
import re
import time
from datetime import datetime

from confluent_kafka import Producer

LOG_PATH = os.environ.get("AUTHORIZER_LOG_PATH", "/kafka-logs/kafka-authorizer.log")
AUDIT_TOPIC = "kafka_authorizer_audit"
POLL_INTERVAL_SECONDS = 1

# Matches the exact wording StandardAuthorizer logs (verified against a real broker, not
# guessed from docs), e.g.:
# [2026-08-03 14:07:12,969] DEBUG Principal = User:ANONYMOUS is Allowed operation = WRITE from
# host = 172.19.0.7 on resource = Topic:LITERAL:wikipedia_edits for request = Produce with
# resourceRefCount = 1 based on rule DefaultAllow (kafka.authorizer.logger)
LOG_LINE_RE = re.compile(
    r"^\[(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d+)\] \w+ "
    r"Principal = (?P<principal>\S+) is (?P<decision>Allowed|Denied) "
    r"operation = (?P<operation>\S+) from host = (?P<host>\S+) "
    r"on resource = (?P<resource>\S+) for request = (?P<request_type>\S+) "
    r"with resourceRefCount = (?P<ref_count>\d+)"
    r"(?: based on rule (?P<rule>\S+))? \(kafka\.authorizer\.logger\)$"
)


def _parse_event_time(ts: str) -> str:
    """'2026-08-03 14:07:12,969' -> '2026-08-03T14:07:12.969' - deliberately no 'Z'/offset:
    Flink's JSON ISO-8601 parser for a plain TIMESTAMP(3) column (not TIMESTAMP_LTZ) expects a
    local, unzoned timestamp - a 'Z' suffix fails to parse and silently nulls the column under
    json.ignore-parse-errors, landing as ClickHouse's DateTime64 epoch-zero default instead of
    the real time (caught by checking a real row after standing the pipeline up). Matches the
    exact shape the working Hive audit listener already emits for the same reason."""
    dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S,%f")
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}"


def parse_authorizer_line(line: str) -> dict | None:
    match = LOG_LINE_RE.match(line.strip())
    if not match:
        return None
    fields = match.groupdict()
    resource_type, _, resource_name = fields["resource"].partition(":")
    resource_pattern_type, _, resource_name = resource_name.partition(":")
    return {
        "principal": fields["principal"],
        "decision": fields["decision"].upper(),
        "operation": fields["operation"],
        "host": fields["host"],
        "resource_type": resource_type,
        "resource_pattern_type": resource_pattern_type,
        "resource_name": resource_name,
        "request_type": fields["request_type"],
        "resource_ref_count": int(fields["ref_count"]),
        "rule": fields["rule"],
        "event_time": _parse_event_time(fields["ts"]),
    }


def _delivery_report(err, msg):
    if err is not None:
        print(f"Delivery failed for {msg.topic()}: {err}")


def tail(path: str):
    """Yields new lines appended to `path`, starting from EOF. Reopens from the start if the
    file shrinks or is replaced (log4j2's hourly RollingFileAppender does both: it renames the
    active file away and starts a fresh empty one)."""
    while not os.path.exists(path):
        print(f"Waiting for {path} to appear...")
        time.sleep(POLL_INTERVAL_SECONDS)

    f = open(path, "r")
    f.seek(0, os.SEEK_END)
    inode = os.fstat(f.fileno()).st_ino

    while True:
        line = f.readline()
        if line:
            yield line
            continue

        time.sleep(POLL_INTERVAL_SECONDS)
        try:
            rotated = os.stat(path).st_ino != inode
        except FileNotFoundError:
            rotated = True
        if rotated:
            f.close()
            while not os.path.exists(path):
                time.sleep(POLL_INTERVAL_SECONDS)
            f = open(path, "r")
            inode = os.fstat(f.fileno()).st_ino


def run():
    bootstrap_servers = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "localhost:9094")
    producer = Producer({"bootstrap.servers": bootstrap_servers, "client.id": "kafka-audit-shipper"})

    print(f"Tailing {LOG_PATH}")
    for line in tail(LOG_PATH):
        event = parse_authorizer_line(line)
        if event is None:
            continue
        producer.produce(
            AUDIT_TOPIC,
            value=json.dumps(event).encode("utf-8"),
            callback=_delivery_report,
        )
        producer.poll(0)


if __name__ == "__main__":
    run()
