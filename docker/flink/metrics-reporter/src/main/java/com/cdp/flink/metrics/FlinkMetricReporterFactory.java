package com.cdp.flink.metrics;

import java.util.Properties;

import org.apache.flink.metrics.reporter.MetricReporter;
import org.apache.flink.metrics.reporter.MetricReporterFactory;

/**
 * Registered via META-INF/services/org.apache.flink.metrics.reporter.MetricReporterFactory and
 * loaded through metrics.reporter.<name>.factory.class. Flink's ReporterSetup always calls
 * MetricReporter#open(MetricConfig) right after this factory method returns regardless of
 * whether the reporter came from a class= or factory.class= config - confirmed by disassembling
 * the real flink-dist-1.20.5.jar (ReporterSetup.createReporterSetup() invokes .open()
 * unconditionally), not assumed from docs - so the actual producer/topic setup happens in
 * FlinkMetricReporter#open() instead of here.
 */
public class FlinkMetricReporterFactory implements MetricReporterFactory {
    @Override
    public MetricReporter createMetricReporter(Properties properties) {
        return new FlinkMetricReporter();
    }
}
