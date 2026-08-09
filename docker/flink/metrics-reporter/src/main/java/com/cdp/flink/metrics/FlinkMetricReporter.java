package com.cdp.flink.metrics;

import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Properties;
import java.util.concurrent.ConcurrentHashMap;

import org.apache.flink.metrics.Counter;
import org.apache.flink.metrics.Gauge;
import org.apache.flink.metrics.Histogram;
import org.apache.flink.metrics.HistogramStatistics;
import org.apache.flink.metrics.Meter;
import org.apache.flink.metrics.Metric;
import org.apache.flink.metrics.MetricConfig;
import org.apache.flink.metrics.MetricGroup;
import org.apache.flink.metrics.reporter.MetricReporter;
import org.apache.flink.metrics.reporter.Scheduled;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.serialization.StringSerializer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Pushes Flink job-level metrics to Kafka on every reporting interval - "job-level" is
 * "query-level" in this platform's terms, since every SQL statement submitted (streaming
 * pipeline jobs, PyFlink bridge jobs, ad-hoc queries through the SQL Gateway) becomes its own
 * distinct Flink job. Mirrors HiveEventListener (docker/hive-metastore/audit-listener) for the
 * Hive Metastore side: one small SPI implementation, fire-and-forget publish, same
 * lake/warehouse path as everything else in this platform. Named for what it reports on
 * (Flink job metrics), not the transport it happens to push over.
 *
 * <p>Job-scope filtering happens here in code, not just via the generic
 * metrics.reporter.<name>.filter.includes config (which is also set, for the stock Prometheus
 * reporter's sake - it has no custom code of ours to lean on). notifyOfAddedMetric() only keeps
 * a metric if its MetricGroup's variables carry {@code <job_id>}/{@code <job_name>} but none of
 * the task/operator/subtask variables Flink registers further down the scope hierarchy - the
 * exact variable name strings ({@code <task_name>}, {@code <task_id>},
 * {@code <task_attempt_id>}, {@code <subtask_index>}, {@code <operator_id>},
 * {@code <operator_name>}) were confirmed against the real scope variable constants in
 * flink-dist-1.20.5.jar's {@code ScopeFormat} class via javap, not assumed from docs.
 *
 * <p>Every {@code report()} call only reads already-registered metrics and sends
 * fire-and-forget - a Kafka outage must never slow down or fail a running Flink job, the same
 * reasoning {@code HiveEventListener} documents for the post-event Hive listener.
 */
public class FlinkMetricReporter implements MetricReporter, Scheduled {

    private static final Logger LOG = LoggerFactory.getLogger(FlinkMetricReporter.class);

    // Matches the ISO-8601-without-'Z' shape Flink's JSON format needs to parse straight into a
    // TIMESTAMP(3) column downstream - same reasoning as HiveEventListener.EVENT_TIME_FORMAT.
    private static final DateTimeFormatter REPORT_TIME_FORMAT =
        DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSS").withZone(ZoneOffset.UTC);

    private static final String[] TASK_SCOPE_VARIABLES = {
        "<task_name>", "<task_id>", "<task_attempt_id>", "<subtask_index>",
        "<operator_id>", "<operator_name>"
    };

    private final Map<String, JobMetric> jobMetrics = new ConcurrentHashMap<>();

    private KafkaProducer<String, String> producer;
    private String topic;

    @Override
    public void open(MetricConfig config) {
        String bootstrapServers = config.getString("bootstrap.servers", "kafka:9092");
        this.topic = config.getString("topic", "flink_job_metrics");

        Properties props = new Properties();
        props.put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, bootstrapServers);
        props.put(ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, StringSerializer.class.getName());
        props.put(ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, StringSerializer.class.getName());
        props.put(ProducerConfig.REQUEST_TIMEOUT_MS_CONFIG, 5000);
        props.put(ProducerConfig.DELIVERY_TIMEOUT_MS_CONFIG, 10000);
        props.put(ProducerConfig.MAX_BLOCK_MS_CONFIG, 2000);
        this.producer = new KafkaProducer<>(props);
    }

    @Override
    public void close() {
        if (producer != null) {
            producer.close();
        }
    }

    @Override
    public void notifyOfAddedMetric(Metric metric, String metricName, MetricGroup group) {
        Map<String, String> variables = group.getAllVariables();
        for (String taskScopeVar : TASK_SCOPE_VARIABLES) {
            if (variables.containsKey(taskScopeVar)) {
                return; // task/operator/subtask-scoped - not a job-level (query-level) metric
            }
        }
        String jobId = variables.get("<job_id>");
        String jobName = variables.get("<job_name>");
        if (jobId == null || jobName == null) {
            return; // not job-scoped at all (e.g. cluster-wide jobmanager metrics)
        }
        jobMetrics.put(group.getMetricIdentifier(metricName), new JobMetric(jobId, jobName, metricName, metric));
    }

    @Override
    public void notifyOfRemovedMetric(Metric metric, String metricName, MetricGroup group) {
        jobMetrics.remove(group.getMetricIdentifier(metricName));
    }

    @Override
    public void report() {
        String reportTime = REPORT_TIME_FORMAT.format(Instant.now());
        for (JobMetric jobMetric : jobMetrics.values()) {
            for (Map.Entry<String, Double> entry : jobMetric.values().entrySet()) {
                double value = entry.getValue();
                if (!Double.isFinite(value)) {
                    continue; // NaN/Infinity isn't valid JSON - drop rather than emit garbage
                }
                publish(jobMetric.jobId, jobMetric.jobName, entry.getKey(), value, reportTime);
            }
        }
    }

    private void publish(String jobId, String jobName, String metricName, double value, String reportTime) {
        String json = String.format(
            "{\"job_id\":\"%s\",\"job_name\":\"%s\",\"metric_name\":\"%s\",\"metric_value\":%s,\"report_time\":\"%s\"}",
            escape(jobId), escape(jobName), escape(metricName), value, reportTime
        );
        try {
            producer.send(new ProducerRecord<>(topic, jobId, json), (metadata, exception) -> {
                if (exception != null) {
                    LOG.warn("Failed to publish job metric to Kafka topic {}", topic, exception);
                }
            });
        } catch (Exception e) {
            LOG.warn("Failed to send job metric for job {}", jobName, e);
        }
    }

    private static String escape(String value) {
        return value == null ? "" : value.replace("\\", "\\\\").replace("\"", "\\\"");
    }

    /**
     * One registered job-scoped metric, plus enough identity to extract its current numeric
     * value(s) on each report() call. A Histogram expands into several suffixed rows
     * (mean/min/max/p50/p95/p99); everything else is a single value. Non-numeric Gauges (e.g.
     * lastCheckpointExternalPath, a String) are skipped - same numeric-only convention Flink's
     * own PrometheusReporter follows.
     */
    private static final class JobMetric {
        final String jobId;
        final String jobName;
        final String metricName;
        final Metric metric;

        JobMetric(String jobId, String jobName, String metricName, Metric metric) {
            this.jobId = jobId;
            this.jobName = jobName;
            this.metricName = metricName;
            this.metric = metric;
        }

        Map<String, Double> values() {
            Map<String, Double> result = new LinkedHashMap<>();
            if (metric instanceof Counter) {
                result.put(metricName, (double) ((Counter) metric).getCount());
            } else if (metric instanceof Gauge) {
                Object value = ((Gauge<?>) metric).getValue();
                if (value instanceof Number) {
                    result.put(metricName, ((Number) value).doubleValue());
                }
            } else if (metric instanceof Meter) {
                result.put(metricName, ((Meter) metric).getRate());
            } else if (metric instanceof Histogram) {
                HistogramStatistics stats = ((Histogram) metric).getStatistics();
                result.put(metricName + "_mean", stats.getMean());
                result.put(metricName + "_min", (double) stats.getMin());
                result.put(metricName + "_max", (double) stats.getMax());
                result.put(metricName + "_p50", stats.getQuantile(0.5));
                result.put(metricName + "_p95", stats.getQuantile(0.95));
                result.put(metricName + "_p99", stats.getQuantile(0.99));
            }
            return result;
        }
    }
}
