package com.cdp.hive.audit;

import java.lang.reflect.Method;
import java.sql.Connection;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.Properties;

import org.apache.hadoop.conf.Configuration;
import org.apache.hadoop.hive.metastore.MetaStoreEventListener;
import org.apache.hadoop.hive.metastore.events.AbortTxnEvent;
import org.apache.hadoop.hive.metastore.events.AddForeignKeyEvent;
import org.apache.hadoop.hive.metastore.events.AddNotNullConstraintEvent;
import org.apache.hadoop.hive.metastore.events.AddPartitionEvent;
import org.apache.hadoop.hive.metastore.events.AddPrimaryKeyEvent;
import org.apache.hadoop.hive.metastore.events.AddSchemaVersionEvent;
import org.apache.hadoop.hive.metastore.events.AddUniqueConstraintEvent;
import org.apache.hadoop.hive.metastore.events.AllocWriteIdEvent;
import org.apache.hadoop.hive.metastore.events.AlterCatalogEvent;
import org.apache.hadoop.hive.metastore.events.AlterDatabaseEvent;
import org.apache.hadoop.hive.metastore.events.AlterISchemaEvent;
import org.apache.hadoop.hive.metastore.events.AlterPartitionEvent;
import org.apache.hadoop.hive.metastore.events.AlterSchemaVersionEvent;
import org.apache.hadoop.hive.metastore.events.AlterTableEvent;
import org.apache.hadoop.hive.metastore.events.CommitTxnEvent;
import org.apache.hadoop.hive.metastore.events.ConfigChangeEvent;
import org.apache.hadoop.hive.metastore.events.CreateCatalogEvent;
import org.apache.hadoop.hive.metastore.events.CreateDatabaseEvent;
import org.apache.hadoop.hive.metastore.events.CreateFunctionEvent;
import org.apache.hadoop.hive.metastore.events.CreateISchemaEvent;
import org.apache.hadoop.hive.metastore.events.CreateTableEvent;
import org.apache.hadoop.hive.metastore.events.DropCatalogEvent;
import org.apache.hadoop.hive.metastore.events.DropConstraintEvent;
import org.apache.hadoop.hive.metastore.events.DropDatabaseEvent;
import org.apache.hadoop.hive.metastore.events.DropFunctionEvent;
import org.apache.hadoop.hive.metastore.events.DropISchemaEvent;
import org.apache.hadoop.hive.metastore.events.DropPartitionEvent;
import org.apache.hadoop.hive.metastore.events.DropSchemaVersionEvent;
import org.apache.hadoop.hive.metastore.events.DropTableEvent;
import org.apache.hadoop.hive.metastore.events.InsertEvent;
import org.apache.hadoop.hive.metastore.events.ListenerEvent;
import org.apache.hadoop.hive.metastore.events.LoadPartitionDoneEvent;
import org.apache.hadoop.hive.metastore.events.OpenTxnEvent;
import org.apache.hadoop.hive.metastore.tools.SQLGenerator;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.serialization.StringSerializer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Publishes every Hive Metastore event to Kafka for audit purposes, using one homogeneous
 * JSON shape regardless of event type: event_type, details, success, event_time. `details` is
 * the event's full payload, not a boiled-down identifier: every top-level getter on the event
 * object (getTable(), getPartitions(), getOldTable()/getNewTable(), ...) is captured, leaning
 * on Thrift's own generated toString() - which already recursively renders every field of
 * nested objects like Table/StorageDescriptor/Partition - so this is the real, complete event
 * content rather than a hand-picked subset. It's still reflection-driven, not per-event-type
 * code, so adding coverage for a new event type never needs a schema change.
 *
 * Overrides every method org.apache.hadoop.hive.metastore.MetaStoreEventListener declares in
 * Hive 3.1.3 - the full set was confirmed with `javap -p` against the real
 * hive-standalone-metastore-3.1.3.jar rather than assumed, since a handful of these (the
 * transaction hooks in particular) take extra Connection/SQLGenerator parameters beyond just
 * the event, which isn't obvious from the event class names alone.
 *
 * This is a post-event listener: by the time any onXxx method runs, the underlying operation
 * has already committed. Throwing from here would still surface as a client-visible RPC error
 * despite that, so every publish is fire-and-forget and every exception is swallowed - a
 * Kafka outage must never make a Hive operation look like it failed.
 */
public class HiveEventListener extends MetaStoreEventListener {

    private static final Logger LOG = LoggerFactory.getLogger(HiveEventListener.class);

    // Flink's JSON format 'ISO-8601' timestamp parser expects the same shape Flink itself
    // writes (no trailing 'Z' UTC designator) - Instant.toString() includes one, which
    // silently fails to parse (json.ignore-parse-errors nulls the field rather than erroring)
    // and lands every event_time as epoch zero downstream. Format explicitly to match.
    private static final DateTimeFormatter EVENT_TIME_FORMAT =
        DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSS").withZone(ZoneOffset.UTC);

    private final KafkaProducer<String, String> producer;
    private final String topic;

    public HiveEventListener(Configuration config) {
        super(config);
        String bootstrapServers = config.get("hive.metastore.audit.kafka.bootstrap.servers", "kafka:9092");
        this.topic = config.get("hive.metastore.audit.kafka.topic", "hive_metastore_audit");

        Properties props = new Properties();
        props.put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, bootstrapServers);
        props.put(ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, StringSerializer.class.getName());
        props.put(ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, StringSerializer.class.getName());
        props.put(ProducerConfig.REQUEST_TIMEOUT_MS_CONFIG, 5000);
        props.put(ProducerConfig.DELIVERY_TIMEOUT_MS_CONFIG, 10000);
        props.put(ProducerConfig.MAX_BLOCK_MS_CONFIG, 2000);
        this.producer = new KafkaProducer<>(props);
    }

    // ==================== databases / tables / partitions ====================
    @Override
    public void onCreateDatabase(CreateDatabaseEvent event) { publish(event); }
    @Override
    public void onDropDatabase(DropDatabaseEvent event) { publish(event); }
    @Override
    public void onAlterDatabase(AlterDatabaseEvent event) { publish(event); }
    @Override
    public void onCreateTable(CreateTableEvent event) { publish(event); }
    @Override
    public void onDropTable(DropTableEvent event) { publish(event); }
    @Override
    public void onAlterTable(AlterTableEvent event) { publish(event); }
    @Override
    public void onAddPartition(AddPartitionEvent event) { publish(event); }
    @Override
    public void onDropPartition(DropPartitionEvent event) { publish(event); }
    @Override
    public void onAlterPartition(AlterPartitionEvent event) { publish(event); }
    @Override
    public void onLoadPartitionDone(LoadPartitionDoneEvent event) { publish(event); }
    @Override
    public void onInsert(InsertEvent event) { publish(event); }

    // ==================== functions ====================
    @Override
    public void onCreateFunction(CreateFunctionEvent event) { publish(event); }
    @Override
    public void onDropFunction(DropFunctionEvent event) { publish(event); }

    // ==================== constraints ====================
    @Override
    public void onAddPrimaryKey(AddPrimaryKeyEvent event) { publish(event); }
    @Override
    public void onAddForeignKey(AddForeignKeyEvent event) { publish(event); }
    @Override
    public void onAddUniqueConstraint(AddUniqueConstraintEvent event) { publish(event); }
    @Override
    public void onAddNotNullConstraint(AddNotNullConstraintEvent event) { publish(event); }
    @Override
    public void onDropConstraint(DropConstraintEvent event) { publish(event); }

    // ==================== schema registry (ISchema/SchemaVersion) ====================
    @Override
    public void onCreateISchema(CreateISchemaEvent event) { publish(event); }
    @Override
    public void onAlterISchema(AlterISchemaEvent event) { publish(event); }
    @Override
    public void onDropISchema(DropISchemaEvent event) { publish(event); }
    @Override
    public void onAddSchemaVersion(AddSchemaVersionEvent event) { publish(event); }
    @Override
    public void onAlterSchemaVersion(AlterSchemaVersionEvent event) { publish(event); }
    @Override
    public void onDropSchemaVersion(DropSchemaVersionEvent event) { publish(event); }

    // ==================== catalogs ====================
    @Override
    public void onCreateCatalog(CreateCatalogEvent event) { publish(event); }
    @Override
    public void onAlterCatalog(AlterCatalogEvent event) { publish(event); }
    @Override
    public void onDropCatalog(DropCatalogEvent event) { publish(event); }

    // ==================== transactions / ACID (extra Connection+SQLGenerator params - the
    // event itself is still all publish() needs) ====================
    @Override
    public void onOpenTxn(OpenTxnEvent event, Connection dbConn, SQLGenerator sqlGenerator) { publish(event); }
    @Override
    public void onCommitTxn(CommitTxnEvent event, Connection dbConn, SQLGenerator sqlGenerator) { publish(event); }
    @Override
    public void onAbortTxn(AbortTxnEvent event, Connection dbConn, SQLGenerator sqlGenerator) { publish(event); }
    @Override
    public void onAllocWriteId(AllocWriteIdEvent event, Connection dbConn, SQLGenerator sqlGenerator) { publish(event); }

    // ==================== misc ====================
    @Override
    public void onConfigChange(ConfigChangeEvent event) { publish(event); }

    private void publish(ListenerEvent event) {
        String eventType = event.getClass().getSimpleName();
        try {
            boolean success = event.getStatus();
            String details = buildDetails(event);
            String json = String.format(
                "{\"event_type\":\"%s\",\"details\":%s,\"success\":%b,\"event_time\":\"%s\"}",
                escape(eventType), quote(details), success, EVENT_TIME_FORMAT.format(Instant.now())
            );
            producer.send(new ProducerRecord<>(topic, eventType, json), (metadata, exception) -> {
                if (exception != null) {
                    LOG.warn("Failed to publish audit event to Kafka topic {}", topic, exception);
                }
            });
        } catch (Exception e) {
            LOG.warn("Failed to build/send audit event for {}", eventType, e);
        }
    }

    /**
     * The event's full payload as a JSON object, itself embedded as a string value in the
     * outer envelope (Flink/ClickHouse need a fixed schema, so a variable-shape nested object
     * per event type can't be its own typed column - it's carried as JSON text instead).
     *
     * Every top-level getter on the event is included (getTable(), getOldTable()/getNewTable(),
     * getPartitions(), getFunction(), ...) except getClass()/getStatus() (Java plumbing /
     * already the sibling `success` field) and getHandler()/getIHMSHandler() (the metastore
     * server's own internal handler object - an identity hashcode, not event data). Nested
     * Hive/Thrift objects (Table, StorageDescriptor, Partition, ...) are rendered with their
     * own toString(), which Thrift's codegen already implements as a complete recursive dump
     * of every set field - so this is the real event content, not a hand-picked summary,
     * without reimplementing Thrift's own serialization.
     */
    private static String buildDetails(ListenerEvent event) {
        StringBuilder sb = new StringBuilder("{");
        boolean first = true;
        for (Method m : event.getClass().getMethods()) {
            if (m.getParameterCount() != 0 || !m.getName().startsWith("get")) {
                continue;
            }
            String name = m.getName();
            // getClass/getStatus are noise (Java plumbing / already the sibling `success`
            // field); getHandler/getIHMSHandler return the metastore server's own internal
            // handler object - a Java identity hashcode, not event data, and it'd repeat
            // verbatim on every single event.
            if (name.equals("getClass") || name.equals("getStatus")
                    || name.equals("getHandler") || name.equals("getIHMSHandler")) {
                continue;
            }
            Object value = safeInvoke(event, m);
            if (value == null) {
                continue;
            }
            if (!first) {
                sb.append(',');
            }
            first = false;
            String field = Character.toLowerCase(name.charAt(3)) + name.substring(4);
            sb.append(quote(field)).append(':').append(quote(safeToString(value)));
        }
        sb.append('}');
        return sb.toString();
    }

    private static Object safeInvoke(Object target, Method m) {
        try {
            return m.invoke(target);
        } catch (Exception e) {
            return null;
        }
    }

    private static String safeToString(Object value) {
        try {
            return String.valueOf(value);
        } catch (Exception e) {
            return "<toString() failed: " + e + ">";
        }
    }

    private static String quote(String value) {
        return "\"" + escape(value) + "\"";
    }

    private static String escape(String value) {
        return value == null ? "" : value.replace("\\", "\\\\").replace("\"", "\\\"")
            .replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t");
    }
}
