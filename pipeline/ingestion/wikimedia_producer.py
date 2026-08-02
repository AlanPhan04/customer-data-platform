"""Bridges the live Wikimedia EventStreams recentchange feed into the Kafka bronze topic.

Unlike a batch producer reading a generated file, this connects to a genuine continuous
Server-Sent-Events push (https://stream.wikimedia.org/v2/stream/recentchange) and forwards
every real edit event as it happens. No API key or signup required.
"""
import json
import os
import time

import requests
from confluent_kafka import Producer

STREAM_URL = os.environ.get(
    "WIKIMEDIA_STREAM_URL", "https://stream.wikimedia.org/v2/stream/recentchange"
)
TOPIC = "wikipedia_edits"
RECONNECT_DELAY_SECONDS = 5

# Wikimedia's robot policy (https://w.wiki/4wJS) rejects requests without a descriptive
# User-Agent identifying the client and a contact point - the default "python-requests/x.x"
# gets a 403.
USER_AGENT = (
    "customer-data-platform/1.0 "
    "(https://github.com/AlanPhan04/customer-data-platform; wikimedia-ingest) "
    "python-requests"
)


def iter_sse_events(lines):
    """Parse an iterable of raw SSE lines into decoded JSON event dicts.

    Follows the SSE wire protocol: `data:` lines accumulate until a blank line flushes
    them as one event, `:`-prefixed lines are comments/heartbeats and are skipped, and
    any other field (`event:`, `id:`, `retry:`) is ignored since this producer doesn't
    need per-event resumption.
    """
    data_lines = []
    for raw in lines:
        if raw is None:
            continue
        line = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        if line == "":
            if data_lines:
                payload = "\n".join(data_lines)
                data_lines = []
                try:
                    yield json.loads(payload)
                except json.JSONDecodeError:
                    continue
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            data_lines.append(line[len("data:"):].lstrip())


def is_canary(event: dict) -> bool:
    """Wikimedia sends synthetic 'canary' events for pipeline health checks - not real edits."""
    return event.get("meta", {}).get("domain") == "canary"


def _delivery_report(err, msg):
    if err is not None:
        print(f"Delivery failed for {msg.topic()}: {err}")


def produce_event(producer: Producer, topic: str, event: dict) -> None:
    key = event.get("wiki")
    producer.produce(
        topic,
        key=key.encode("utf-8") if key else None,
        value=json.dumps(event).encode("utf-8"),
        callback=_delivery_report,
    )


def run():
    bootstrap_servers = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "localhost:9094")
    producer = Producer({"bootstrap.servers": bootstrap_servers})

    while True:
        try:
            with requests.get(
                STREAM_URL,
                stream=True,
                headers={"Accept": "text/event-stream", "User-Agent": USER_AGENT},
                timeout=(10, None),
            ) as response:
                response.raise_for_status()
                print(f"Connected to {STREAM_URL}")
                for event in iter_sse_events(response.iter_lines(decode_unicode=True)):
                    if is_canary(event):
                        continue
                    produce_event(producer, TOPIC, event)
                    producer.poll(0)
        except requests.RequestException as e:
            print(f"Stream error: {e}; reconnecting in {RECONNECT_DELAY_SECONDS}s")
            producer.flush()
            time.sleep(RECONNECT_DELAY_SECONDS)


if __name__ == "__main__":
    run()
