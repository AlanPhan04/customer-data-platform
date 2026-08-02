FROM curlimages/curl:latest AS fetch
RUN mkdir /tmp/jars && cd /tmp/jars && \
    curl -fSL -O https://repo1.maven.org/maven2/com/mysql/mysql-connector-j/9.1.0/mysql-connector-j-9.1.0.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-aws/3.1.0/hadoop-aws-3.1.0.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/com/amazonaws/aws-java-sdk-bundle/1.11.271/aws-java-sdk-bundle-1.11.271.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/kafka/kafka-clients/3.7.1/kafka-clients-3.7.1.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/slf4j/slf4j-api/1.7.36/slf4j-api-1.7.36.jar

# Compiles the audit listener (audit-listener/) that publishes DDL events to Kafka - see
# hive-conf/hive-site.xml's hive.metastore.event.listeners. Only our one class gets built here;
# hive-metastore and kafka-clients are `provided` in its pom.xml since both are already on the
# classpath at runtime (hive-metastore from the base image, kafka-clients fetched above).
FROM maven:3.9-eclipse-temurin-8 AS audit-build
WORKDIR /build
COPY audit-listener/pom.xml .
COPY audit-listener/src ./src
RUN mvn -q -B package

FROM apache/hive:3.1.3
# fs.defaultFS is s3a://raw (see configs/hive-conf/core-site.xml), so the metastore itself
# needs S3AFileSystem + the AWS SDK on its classpath, not just Flink's own S3 plugin.
COPY --from=fetch /tmp/jars/ /opt/hive/auxlib/
COPY --from=audit-build /build/target/hive-audit-listener-*.jar /opt/hive/auxlib/

