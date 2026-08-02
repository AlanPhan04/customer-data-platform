FROM curlimages/curl:latest AS fetch
RUN mkdir /tmp/jars && cd /tmp/jars && \
    curl -fSL -O https://repo1.maven.org/maven2/com/mysql/mysql-connector-j/9.1.0/mysql-connector-j-9.1.0.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-aws/3.1.0/hadoop-aws-3.1.0.jar && \
    curl -fSL -O https://repo1.maven.org/maven2/com/amazonaws/aws-java-sdk-bundle/1.11.271/aws-java-sdk-bundle-1.11.271.jar

FROM apache/hive:3.1.3
# fs.defaultFS is s3a://raw (see configs/hive-conf/core-site.xml), so the metastore itself
# needs S3AFileSystem + the AWS SDK on its classpath, not just Flink's own S3 plugin.
COPY --from=fetch /tmp/jars/ /opt/hive/auxlib/

