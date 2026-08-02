import json

from pipeline.ingestion import wikimedia_producer


def test_iter_sse_events_parses_data_lines_and_skips_comments():
    edit_event = {"wiki": "enwiki", "title": "Some Page", "meta": {"domain": "en.wikipedia.org"}}
    lines = [
        ": heartbeat",
        "event: message",
        "id: 1",
        f"data: {json.dumps(edit_event)}",
        "",
    ]

    events = list(wikimedia_producer.iter_sse_events(lines))

    assert events == [edit_event]


def test_iter_sse_events_ignores_malformed_json():
    lines = ["data: {not valid json", "", "data: {}", ""]

    events = list(wikimedia_producer.iter_sse_events(lines))

    assert events == [{}]


def test_is_canary_filters_canary_domain():
    assert wikimedia_producer.is_canary({"meta": {"domain": "canary"}}) is True
    assert wikimedia_producer.is_canary({"meta": {"domain": "en.wikipedia.org"}}) is False
    assert wikimedia_producer.is_canary({}) is False


def test_produce_event_publishes_with_wiki_as_key(mocker):
    producer = mocker.Mock()
    event = {"wiki": "enwiki", "title": "Some Page"}

    wikimedia_producer.produce_event(producer, "wikipedia_edits", event)

    producer.produce.assert_called_once()
    call = producer.produce.call_args
    assert call.args[0] == "wikipedia_edits"
    assert call.kwargs["key"] == b"enwiki"
    assert json.loads(call.kwargs["value"]) == event
