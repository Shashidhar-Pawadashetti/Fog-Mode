"""DynamoDB and SNS are isolated by the shared Moto fixtures."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import json
import logging
from unittest.mock import Mock

from botocore.exceptions import ClientError, EndpointConnectionError, ReadTimeoutError
import pytest

import alert_outbox
import app
from test_backend import clock, new_trip, publish, resources, sim


def outbox():
    return app.table("ALERT_OUTBOX_TABLE")


def get(event_id):
    return app.load("ALERT_OUTBOX_TABLE", {"eventId": event_id})


def queue_only(monkeypatch):
    tid = new_trip()["tripId"]
    with monkeypatch.context() as patch:
        # Simulate the evaluator stopping just after committing the transaction.
        patch.setattr(alert_outbox, "try_delivery", Mock())
        sim(tid, "delay", addMinutes=27)
    return tid, app.trip_by_id(tid)["pendingAlert"]["eventId"]


def test_committed_message_survives_restart_and_duplicate_delivery(publish, clock, monkeypatch, caplog):
    tid, key = queue_only(monkeypatch)
    pending = get(key)
    assert pending["status"] == "PENDING" and pending["attempts"] == 0
    assert "lastAlertId" not in app.trip_by_id(tid)
    publish.assert_not_called()
    with caplog.at_level(logging.INFO):
        app.poller({}, None)
    assert get(key)["status"] == "DELIVERED" and "dueAt" not in get(key)
    assert app.trip_by_id(tid)["lastAlertId"] == key
    assert publish.call_args.kwargs["Message"] == pending["message"]
    assert json.loads(pending["message"])["eventId"] == key
    assert publish.call_args.kwargs["MessageAttributes"]["tripId"]["StringValue"] == tid
    assert "status=DELIVERED" in caplog.text and tid not in caplog.text
    alert_outbox.deliver(outbox(), key, clock[0] + 200)
    app.evaluate(tid)
    publish.assert_called_once()


def test_duplicate_enqueue_rolls_back_trip_update(publish, clock, monkeypatch):
    tid, key = queue_only(monkeypatch)
    trip = app.trip_by_id(tid)
    with pytest.raises(ClientError) as error:
        app.replace_trip({**trip, "state": "CLEAR"}, {"eventId": key}, clock[0])
    assert app.conditional_conflict(error.value)
    assert app.trip_by_id(tid) == trip
    assert get(key)["status"] == "PENDING"
    publish.assert_not_called()


def test_concurrent_delivery_fences_second_worker(publish, clock, monkeypatch):
    tid, key = queue_only(monkeypatch)
    stale = get(key)
    started, finish = Event(), Event()

    def blocked_publish(**kwargs):
        started.set()
        assert finish.wait(timeout=10)
        return {"MessageId": "accepted"}

    publish.side_effect = blocked_publish
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(alert_outbox.deliver, outbox(), key, clock[0])
        try:
            assert started.wait(timeout=10)
            assert get(key)["status"] == "SENDING"
            assert "lastAlertId" not in app.trip_by_id(tid)
            # A second worker that already read PENDING must still lose its transaction.
            assert alert_outbox.claim(outbox(), stale, clock[0]) is None
            alert_outbox.deliver(outbox(), key, clock[0])
        finally:
            finish.set()
        worker.result()
    publish.assert_called_once()
    assert get(key)["status"] == "DELIVERED"


@pytest.mark.parametrize("failure", [
    ClientError({"Error": {"Code": "ThrottlingException"}}, "Publish"),
    EndpointConnectionError(endpoint_url="https://example.invalid"),
])
def test_retry_only_when_due_with_identical_payload(publish, clock, failure):
    tid = new_trip()["tripId"]
    publish.side_effect = [failure, {"MessageId": "accepted"}]
    sim(tid, "delay", addMinutes=27)
    key = app.trip_by_id(tid)["pendingAlert"]["eventId"]
    assert get(key)["dueAt"] == clock[0] + 60
    app.evaluate(tid)
    alert_outbox.deliver(outbox(), key, clock[0] + 59)
    publish.assert_called_once()
    clock[0] += 60
    app.poller({}, None)
    assert get(key)["status"] == "DELIVERED" and get(key)["attempts"] == 2
    assert publish.call_count == 2 and publish.call_args_list[0] == publish.call_args_list[1]


@pytest.mark.parametrize("code,attempts", [("AuthorizationError", 1), ("InternalError", 5)])
def test_permanent_or_exhausted_failure_is_terminal(publish, clock, code, attempts, caplog):
    tid = new_trip()["tripId"]
    publish.side_effect = ClientError({"Error": {"Code": code}}, "Publish")
    sim(tid, "delay", addMinutes=27)
    key = app.trip_by_id(tid)["pendingAlert"]["eventId"]
    for n in range(attempts - 1):
        clock[0] += 60 * 2**n
        alert_outbox.drain(outbox(), clock[0])
    assert get(key)["status"] == "FAILED" and "dueAt" not in get(key)
    assert "status=FAILED" in caplog.text
    assert "lastAlertId" not in app.trip_by_id(tid)
    app.evaluate(tid)
    alert_outbox.drain(outbox(), clock[0] + 1800)
    assert publish.call_count == attempts


def test_lost_sns_response_is_held_for_review(publish, clock):
    tid = new_trip()["tripId"]
    publish.side_effect = ReadTimeoutError(endpoint_url="https://example.invalid")
    sim(tid, "delay", addMinutes=27)
    key = app.trip_by_id(tid)["pendingAlert"]["eventId"]
    assert get(key)["status"] == "UNKNOWN"
    clock[0] += 600
    app.poller({}, None)
    publish.assert_called_once()
    assert "lastAlertId" not in app.trip_by_id(tid)


def test_abandoned_publish_is_not_replayed(publish, clock, monkeypatch):
    tid, key = queue_only(monkeypatch)
    assert alert_outbox.claim(outbox(), get(key), clock[0])
    clock[0] += 60
    app.poller({}, None)
    assert get(key)["status"] == "UNKNOWN"
    assert "lastAlertId" not in app.trip_by_id(tid)
    publish.assert_not_called()


def test_failed_trip_ack_retries_bookkeeping_only(publish, clock, monkeypatch):
    tid = new_trip()["tripId"]
    failure = ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "UpdateItem")
    with monkeypatch.context() as patch:
        patch.setattr(alert_outbox, "acknowledge", Mock(side_effect=failure))
        sim(tid, "delay", addMinutes=27)
    key = app.trip_by_id(tid)["pendingAlert"]["eventId"]
    assert get(key)["status"] == "ACCEPTED"
    clock[0] += 60
    app.poller({}, None)
    assert app.trip_by_id(tid)["lastAlertId"] == key
    assert get(key)["status"] == "DELIVERED"
    publish.assert_called_once()


def test_due_index_failure_retries_next_tick_without_blocking_trips(publish, clock, monkeypatch, caplog):
    _, key = queue_only(monkeypatch)
    tid = new_trip()["tripId"]
    sim(tid, "delay", addMinutes=12)
    clock[0] += 60
    store = outbox()
    original = app.table
    monkeypatch.setattr(app, "table", lambda name: store if name == "ALERT_OUTBOX_TABLE" else original(name))
    failure = ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "Query")
    with monkeypatch.context() as patch:
        patch.setattr(store, "query", Mock(side_effect=failure))
        app.poller({}, None)
    assert "index query failed" in caplog.text
    assert app.trip_by_id(tid)["state"] == "AMBER"
    assert get(key)["status"] == "PENDING"
    clock[0] += 60
    app.poller({}, None)
    assert get(key)["status"] == "DELIVERED"
    assert publish.call_count == 2


def emitted_metrics(capsys):
    values = {}
    for line in capsys.readouterr().out.splitlines():
        record = json.loads(line)
        definition, = record["_aws"]["CloudWatchMetrics"]
        metric, = definition["Metrics"]
        name = metric["Name"]
        assert metric["Unit"] == ("Seconds" if name == "PendingOverdueSeconds" else "Count")
        assert definition["Namespace"] == "FogMode/Alerts"
        assert definition["Dimensions"] == [["OutboxTable"]]
        assert set(record) == {"_aws", "OutboxTable", name}
        values.setdefault(name, []).append(record[name])
    return values


def test_count_committed_enqueues_retries_and_delivery_once(publish, clock, monkeypatch, capsys):
    tid, key = queue_only(monkeypatch)
    assert emitted_metrics(capsys) == {"AlertsEnqueued": [1]}
    publish.side_effect = [ClientError({"Error": {"Code": "Throttling"}}, "Publish"),
                           {"MessageId": "accepted"}]
    alert_outbox.drain(outbox(), clock[0])
    # A scheduled retry is not an attempt until a worker claims it.
    alert_outbox.drain(outbox(), clock[0] + 59)
    assert emitted_metrics(capsys) == {"PendingOverdueSeconds": [0, 0]}
    alert_outbox.drain(outbox(), clock[0] + 360)
    alert_outbox.deliver(outbox(), key, clock[0] + 361)
    assert emitted_metrics(capsys) == {"AlertsRetried": [1], "AlertsDelivered": [1],
                                       "PendingOverdueSeconds": [300, 0]}
    assert app.trip_by_id(tid)["lastAlertId"] == key


@pytest.mark.parametrize("error,metric", [
    (ReadTimeoutError(endpoint_url="https://example.invalid"), "AlertsUnknown"),
    (ClientError({"Error": {"Code": "AuthorizationError"}}, "Publish"), "AlertsFailed"),
])
def test_terminal_metric_only_after_successful_transition(publish, clock, monkeypatch, capsys, caplog, error, metric):
    _, key = queue_only(monkeypatch)
    stale = get(key)
    publish.side_effect = error
    alert_outbox.deliver(outbox(), key, clock[0])
    # An old copy cannot publish another metric for a lost conditional write.
    assert alert_outbox.transition(outbox(), stale, "FAILED") is None
    assert emitted_metrics(capsys) == {"AlertsEnqueued": [1], metric: [1]}
    assert f"eventId={key}" in caplog.text


def test_incomplete_outbox_check_does_not_emit_a_healthy_zero(monkeypatch, capsys):
    table = Mock()
    monkeypatch.setenv("ALERT_OUTBOX_TABLE", "test-table")
    failure = ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "Query")
    table.query.side_effect = [failure, {"Items": [{"eventId": "test"}]}]
    table.get_item.side_effect = failure
    alert_outbox.drain(table, 100)
    alert_outbox.drain(table, 160)
    assert emitted_metrics(capsys) == {}


def test_stdout_failure_does_not_interrupt_delivery(publish, clock, monkeypatch):
    tid = new_trip()["tripId"]
    monkeypatch.setattr("builtins.print", Mock(side_effect=OSError()))
    sim(tid, "delay", addMinutes=27)
    publish.assert_called_once()
    assert get(app.trip_by_id(tid)["lastAlertId"])["status"] == "DELIVERED"
