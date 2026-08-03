from pipeline.ingestion.kafka_authorizer_audit_shipper import parse_authorizer_line

# Real line captured from a live StandardAuthorizer (`kafka-authorizer.log`, DEBUG level) -
# not hand-derived from docs, since the exact wording isn't documented anywhere.
ALLOWED_PRODUCE_LINE = (
    "[2026-08-03 14:07:12,969] DEBUG Principal = User:ANONYMOUS is Allowed "
    "operation = WRITE from host = 172.19.0.7 on resource = Topic:LITERAL:wikipedia_edits "
    "for request = Produce with resourceRefCount = 1 based on rule DefaultAllow "
    "(kafka.authorizer.logger)"
)


def test_parse_authorizer_line_parses_allowed_produce():
    event = parse_authorizer_line(ALLOWED_PRODUCE_LINE)

    assert event == {
        "principal": "User:ANONYMOUS",
        "decision": "ALLOWED",
        "operation": "WRITE",
        "host": "172.19.0.7",
        "resource_type": "Topic",
        "resource_pattern_type": "LITERAL",
        "resource_name": "wikipedia_edits",
        "request_type": "Produce",
        "resource_ref_count": 1,
        "rule": "DefaultAllow",
        "event_time": "2026-08-03T14:07:12.969",
    }


def test_parse_authorizer_line_parses_denied():
    line = (
        "[2026-08-03 14:07:12,969] INFO Principal = User:ANONYMOUS is Denied "
        "operation = WRITE from host = 172.19.0.7 on resource = Topic:LITERAL:restricted-topic "
        "for request = Produce with resourceRefCount = 1 based on rule DefaultDeny "
        "(kafka.authorizer.logger)"
    )

    event = parse_authorizer_line(line)

    assert event["decision"] == "DENIED"
    assert event["resource_name"] == "restricted-topic"
    assert event["rule"] == "DefaultDeny"


def test_parse_authorizer_line_ignores_unrelated_log_lines():
    assert parse_authorizer_line("[2026-08-03 14:07:12,969] INFO Kafka Server started (kafka)") is None
