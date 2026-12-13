# Spark Thrift Server (HiveServer2 protocol) for the query editor's "Spark SQL" backend.
# Spark 4.1.4 + Iceberg 1.12.0 (table format v3), Hive Metastore + RustFS (s3a) from this stack.
# Built from the Apache tarball instead of the apache/spark image so the exact patch version is pinned.
FROM eclipse-temurin:17-jre-jammy

ARG SPARK_VERSION=4.1.4
ARG SCALA_BINARY=2.13
ARG ICEBERG_VERSION=1.12.0
ARG HADOOP_VERSION=3.4.2
ARG AWS_SDK_VERSION=2.29.52
ARG MAVEN=https://repo1.maven.org/maven2
# Tried in order: dlcdn only keeps the latest releases, archive.apache.org keeps all of them (but is blocked on some networks)
ARG SPARK_MIRRORS="https://dlcdn.apache.org/spark https://archive.apache.org/dist/spark"

ENV SPARK_HOME=/opt/spark PATH=/opt/spark/bin:/opt/spark/sbin:$PATH

RUN set -eux; \
    apt-get update; apt-get install -y --no-install-recommends curl procps tini; rm -rf /var/lib/apt/lists/*; \
    ok=0; for m in ${SPARK_MIRRORS}; do \
      base="${m}/spark-${SPARK_VERSION}"; \
      if curl -fsSL --connect-timeout 20 --retry 2 -o /tmp/spark.tgz "${base}/spark-${SPARK_VERSION}-bin-hadoop3.tgz" \
         && curl -fsSL --connect-timeout 20 --retry 2 -o /tmp/spark.tgz.sha512 "${base}/spark-${SPARK_VERSION}-bin-hadoop3.tgz.sha512"; then ok=1; break; fi; \
    done; test "$ok" = 1; \
    echo "$(awk '{print $1}' /tmp/spark.tgz.sha512 | tr -d '\n')  /tmp/spark.tgz" | sha512sum -c -; \
    mkdir -p "$SPARK_HOME"; tar -xzf /tmp/spark.tgz -C "$SPARK_HOME" --strip-components=1; rm /tmp/spark.tgz*; \
    test -f "$SPARK_HOME/jars/hadoop-client-api-${HADOOP_VERSION}.jar"  # HADOOP_VERSION must match the bundle

RUN set -eux; cd "$SPARK_HOME/jars"; \
    curl -fsSLO "${MAVEN}/org/apache/iceberg/iceberg-spark-runtime-4.1_${SCALA_BINARY}/${ICEBERG_VERSION}/iceberg-spark-runtime-4.1_${SCALA_BINARY}-${ICEBERG_VERSION}.jar"; \
    curl -fsSLO "${MAVEN}/org/apache/hadoop/hadoop-aws/${HADOOP_VERSION}/hadoop-aws-${HADOOP_VERSION}.jar"; \
    curl -fsSLO "${MAVEN}/software/amazon/awssdk/bundle/${AWS_SDK_VERSION}/bundle-${AWS_SDK_VERSION}.jar"

COPY conf/ $SPARK_HOME/conf/
RUN useradd --create-home --uid 185 spark && mkdir -p /opt/spark/work /tmp/spark-events && chown -R spark /opt/spark/work /tmp/spark-events
USER spark

# 10000: Thrift (JDBC/PyHive), 4040: Spark UI + REST monitoring API (read by Nala's runtime analysis)
EXPOSE 10000 4040
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["bash", "-c", "exec spark-submit --class org.apache.spark.sql.hive.thriftserver.HiveThriftServer2 --name spark-thrift --master \"${SPARK_MASTER:-local[*]}\" spark-internal"]
