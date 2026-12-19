import json
import boto3
import pytest
from moto import mock_aws
import app


@pytest.fixture
def resources(monkeypatch):
    with mock_aws():
        monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
        db = boto3.resource("dynamodb")
        for env, name, pk, sk in [
            ("TRIPS_TABLE", "Trips", "tripId", None),
            ("FEED_TABLE", "FeedCache", "trainKey", None),
            ("STATIONS_TABLE", "Stations", "stationId", None),
            ("TIMETABLE_TABLE", "Timetable", "routeId", "offsetMin"),
        ]:
            monkeypatch.setenv(env, name)
            fields = [{"AttributeName": pk, "AttributeType": "S"}]
            keys = [{"AttributeName": pk, "KeyType": "HASH"}]
            if sk:
                fields.append({"AttributeName": sk, "AttributeType": "N"})
                keys.append({"AttributeName": sk, "KeyType": "RANGE"})
            db.create_table(TableName=name, KeySchema=keys, AttributeDefinitions=fields, BillingMode="PAY_PER_REQUEST")
        sns = boto3.client("sns")
        topic = sns.create_topic(Name="demo")["TopicArn"]
        monkeypatch.setenv("ALERT_TOPIC_ARN", topic)
        monkeypatch.setenv("ALERT_COOLDOWN_SECONDS", "0")
        app.seed_handler({}, None)
        monkeypatch.setattr(app, "invoke_evaluate", app.evaluate)
        yield sns, topic


def event(data, action=None):
    return {"body": json.dumps(data), "pathParameters": {"action": action}}


def new_trip():
    t = app.now()
    result = app.create_handler(event({"leg1": {"train": "L1", "scheduledArrivalEpoch": t + 600},
                                      "leg2": {"train": "L2", "scheduledDepartureEpoch": t + 1800},
                                      "riderProfile": "normal"}), None)
    assert result["statusCode"] == 200
    return json.loads(result["body"])


def sim(trip_id, action, **data):
    result = app.simulator_handler(event({"tripId": trip_id, **data}, action), None)
    assert result["statusCode"] == 200, result
    return json.loads(result["body"])


def test_demo_flow(resources, monkeypatch):
    sns, topic = resources
    sent = []
    original = sns.publish
    # Intercept only SNS sends and retain real moto publish validation.
    real_client = boto3.client
    class RecordingSNS:
        def publish(self, **kwargs):
            sent.append(json.loads(kwargs["Message"]))
            return original(**kwargs)
    monkeypatch.setattr(app.boto3, "client", lambda name, *a, **k: RecordingSNS() if name == "sns" else real_client(name, *a, **k))
    trip = new_trip()
    tid = trip["tripId"]
    assert trip["state"] == "CLEAR"
    assert sim(tid, "delay", addMinutes=12)["state"] == "CLEAR"
    assert sim(tid, "delay", addMinutes=0)["state"] == "AMBER"
    assert sim(tid, "delay", addMinutes=15)["state"] == "RED"
    assert sim(tid, "delay", addMinutes=0)["state"] == "RED"
    assert [m["state"] for m in sent] == ["AMBER", "RED"]


def test_freeze_and_reset(resources):
    trip = new_trip()
    tid = trip["tripId"]
    sim(tid, "freeze", freeze=True)
    frozen = app.cache_for(app.trip_by_id(tid))
    sim(tid, "delay", addMinutes=10)
    assert app.cache_for(app.trip_by_id(tid)) == frozen
    assert sim(tid, "freeze", freeze=False)["leg1"]["delayMin"] == 10
    assert sim(tid, "reset")["leg1"]["delayMin"] == 0


def test_contract_mock_and_errors(resources):
    result = app.state_handler({"pathParameters": {"tripId": "mock"}}, None)
    assert json.loads(result["body"])["state"] == "AMBER"
    missing = app.state_handler({"pathParameters": {"tripId": "unknown"}}, None)
    assert missing["statusCode"] == 404
    invalid = app.create_handler(event({"riderProfile": "unknown"}), None)
    assert invalid["statusCode"] == 400


def test_adaptive_poll(resources):
    trip = new_trip()
    tid = trip["tripId"]
    assert app.poller({}, None)["processed"] == 1
    stored = app.trip_by_id(tid)
    assert 50 <= int(stored["nextPollEpoch"]) - app.now() <= 60
    assert app.poller({}, None)["processed"] == 0


def test_far_poll_uses_five_minutes(resources):
    t = app.now()
    trip = app.create({"leg1": {"train": "L1", "scheduledArrivalEpoch": t + 3600},
                       "leg2": {"train": "L2", "scheduledDepartureEpoch": t + 4800}})
    app.poller({}, None)
    assert 290 <= int(app.trip_by_id(trip["tripId"])["nextPollEpoch"]) - app.now() <= 300


def test_cooldown_delivers_deferred_red_once(resources, monkeypatch):
    monkeypatch.setenv("ALERT_COOLDOWN_SECONDS", "300")
    clock = [app.now()]
    monkeypatch.setattr(app, "now", lambda: clock[0])
    tid = new_trip()["tripId"]
    sim(tid, "delay", addMinutes=12)
    sim(tid, "delay", addMinutes=0)
    amber = app.trip_by_id(tid)
    assert amber["state"] == "AMBER" and amber["lastAlertEpoch"] == clock[0]
    sim(tid, "delay", addMinutes=15)
    red = app.trip_by_id(tid)
    assert red["state"] == "RED" and red["pendingAlert"]["state"] == "RED"
    assert red["lastAlertEpoch"] == amber["lastAlertEpoch"]
    clock[0] += 301
    app.evaluate(tid)
    delivered = app.trip_by_id(tid)
    assert "pendingAlert" not in delivered and delivered["lastAlertEpoch"] == clock[0]
    clock[0] += 301
    app.evaluate(tid)
    assert app.trip_by_id(tid)["lastAlertEpoch"] == delivered["lastAlertEpoch"]


def test_mock_matches_shared_contract():
    from pathlib import Path
    expected = json.loads((Path(__file__).parents[1] / "contract" / "trip-state.example.json").read_text())
    result = app.state_handler({"pathParameters": {"tripId": "mock"}}, None)
    assert json.loads(result["body"]) == expected
