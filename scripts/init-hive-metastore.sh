#!/bin/bash
set -e

# The MySQL JDBC driver is baked into /opt/hive/auxlib by docker/hive-metastore/Dockerfile.

# Step 1: Initialize Hive metastore schema (idempotent - skip if already initialized)
echo "Checking Hive metastore schema..."
if schematool -dbType mysql -info; then
  echo "Schema already initialized."
else
  echo "Running Hive schema initialization..."
  schematool -dbType mysql -initSchema
fi

# Step 2: Start Hive metastore service
echo "Starting Hive metastore service..."
hive --service metastore
