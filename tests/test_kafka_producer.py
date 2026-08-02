import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline.ingestion import kafka_producer


def test_file_to_topic_mapping_matches_fmcg_data_output():
    expected_files = {
        "product_catalog.json",
        "customer_profile.json",
        "loyalty_data.json",
        "purchase_events.json",
        "behavior_events.json",
        "rfm_scores.json",
        "clv_scores.json",
    }
    assert set(kafka_producer.FILE_TO_TOPIC.keys()) == expected_files


def test_produce_file_publishes_each_record(tmp_path, mocker, monkeypatch):
    monkeypatch.setattr(kafka_producer, "DATA_PATH", str(tmp_path))
    records = [
        {"customer_id": "C0001", "region": "North"},
        {"customer_id": "C0002", "region": "South"},
    ]
    (tmp_path / "customer_profile.json").write_text(json.dumps(records))

    producer = mocker.Mock()
    count = kafka_producer.produce_file(producer, "customer_profile.json", "customer_profile")

    assert count == 2
    assert producer.produce.call_count == 2
    first_call = producer.produce.call_args_list[0]
    assert first_call.args[0] == "customer_profile"
    assert first_call.kwargs["key"] == b"C0001"
    assert json.loads(first_call.kwargs["value"]) == records[0]
    producer.flush.assert_called_once()


def test_produce_file_skips_missing_file(tmp_path, mocker, monkeypatch):
    monkeypatch.setattr(kafka_producer, "DATA_PATH", str(tmp_path))
    producer = mocker.Mock()

    count = kafka_producer.produce_file(producer, "does_not_exist.json", "some_topic")

    assert count == 0
    producer.produce.assert_not_called()
