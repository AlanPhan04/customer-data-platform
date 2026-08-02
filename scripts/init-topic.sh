#!/bin/bash
set -e

# Idempotent by design: skip topics that already exist rather than delete+recreate them.
# This script used to unconditionally delete-then-create every topic on every run, which
# is destructive (Kafka has no persistent volume in this stack, so a topic delete loses all
# data) and it turned out to fire more often than expected - `docker compose up
# --force-recreate <service>` can cascade through the dependency graph and rerun already-
# completed one-shot containers like this one. Use `--reset` to force the old wipe-and-recreate
# behavior when you actually want a clean slate (e.g. after changing partition counts).

BOOTSTRAP="${KAFKA_BOOTSTRAP_SERVER:-localhost:9092}"
BIN="${KAFKA_BIN:-/opt/kafka/bin}"
RESET=false
[ "$1" = "--reset" ] && RESET=true

TOPICS=(
  behavior_events
  purchase_events
  customer_profile
  customer_loyalty
  product_catalog
  customer_rfm
  customer_clv
  behavior_events_gold
  purchase_events_gold
  customer_profile_gold
  customer_loyalty_gold
  product_catalog_gold
  customer_rfm_gold
  customer_clv_gold
  customer_segment_profile
)

EXISTING=$("$BIN/kafka-topics.sh" --bootstrap-server "$BOOTSTRAP" --list)

for topic in "${TOPICS[@]}"; do
  if echo "$EXISTING" | grep -qx "$topic"; then
    if [ "$RESET" = true ]; then
      echo "Resetting topic: $topic"
      "$BIN/kafka-topics.sh" --bootstrap-server "$BOOTSTRAP" --topic "$topic" --delete --if-exists
      "$BIN/kafka-topics.sh" --bootstrap-server "$BOOTSTRAP" --topic "$topic" --create --partitions 3 --replication-factor 1
    else
      echo "Topic already exists, skipping: $topic"
    fi
  else
    echo "Creating topic: $topic"
    "$BIN/kafka-topics.sh" --bootstrap-server "$BOOTSTRAP" --topic "$topic" --create --partitions 3 --replication-factor 1
  fi
done
