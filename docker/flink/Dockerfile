FROM flink:1.20.5-scala_2.12-java11

RUN apt-get update && \
    apt-get install -y python3 python3-pip python3-dev curl && \
    ln -s /usr/bin/python3 /usr/bin/python && \
    rm -rf /var/lib/apt/lists/*

RUN pip3 install --no-cache-dir apache-flink==1.20.5 confluent-kafka

# Kafka SQL connector, Hive SQL connector (shaded for Hive's own deps, but NOT for Hadoop -
# a real Hadoop classpath is still expected), and the generic JDBC connector. flink-connector-jdbc
# has no ClickHouse dialect yet, so ClickHouse is reached through its MySQL wire-protocol port
# (9004) using the MySQL dialect/driver instead - hence mysql-connector-j, not a ClickHouse driver.
RUN cd /opt/flink/lib && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/flink/flink-sql-connector-kafka/3.4.0-1.20/flink-sql-connector-kafka-3.4.0-1.20.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/flink/flink-sql-connector-hive-3.1.3_2.12/1.20.5/flink-sql-connector-hive-3.1.3_2.12-1.20.5.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/flink/flink-connector-jdbc/3.3.0-1.20/flink-connector-jdbc-3.3.0-1.20.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/mysql/mysql-connector-java/8.0.28/mysql-connector-java-8.0.28.jar

# Minimal Hadoop classpath the Hive connector needs (HiveCatalog extends Hadoop's Configuration),
# plus S3A support so it can resolve s3a://raw/... (RustFS) table locations.
RUN cd /opt/flink/lib && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-common/3.1.3/hadoop-common-3.1.3.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-auth/3.1.3/hadoop-auth-3.1.3.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-mapreduce-client-core/3.1.3/hadoop-mapreduce-client-core-3.1.3.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-aws/3.1.0/hadoop-aws-3.1.0.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/com/amazonaws/aws-java-sdk-bundle/1.11.271/aws-java-sdk-bundle-1.11.271.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/commons/commons-configuration2/2.1.1/commons-configuration2-2.1.1.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/commons-logging/commons-logging/1.2/commons-logging-1.2.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/commons/commons-text/1.6/commons-text-1.6.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/com/google/guava/guava/27.1-jre/guava-27.1-jre.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/com/google/guava/failureaccess/1.0.1/failureaccess-1.0.1.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/codehaus/woodstox/woodstox-core-asl/4.4.1/woodstox-core-asl-4.4.1.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/codehaus/woodstox/stax2-api/3.1.4/stax2-api-3.1.4.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/htrace/htrace-core4/4.1.0-incubating/htrace-core4-4.1.0-incubating.jar

# S3A filesystem support for s3a://raw/... (RustFS), bundled Flink plugin.
RUN mkdir -p /opt/flink/plugins/flink-s3-fs-hadoop && \
    cp /opt/flink/opt/flink-s3-fs-hadoop-1.20.5.jar /opt/flink/plugins/flink-s3-fs-hadoop/
