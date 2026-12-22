import json
from unittest.mock import Mock
import boto3
from botocore.exceptions import ClientError
import pytest
from moto import mock_aws
import app


@pytest.fixture
def resources(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_ROLE_ARN", raising=False)
    monkeypatch.delenv("REQUIRE_UNIQUE_IDENTITY", raising=False)
    monkeypatch.delenv("ENABLE_EMAIL_ALERTS", raising=False)
    with mock_aws():
        monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
        db = boto3.resource("dynamodb")
        for env, name, pk, sk in [
            ("ALERT_OUTBOX_TABLE", "AlertOutbox", "eventId", None),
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
            indexes = {}
            if name == "AlertOutbox":
                fields.extend([{"AttributeName": "queue", "AttributeType": "S"},
                               {"AttributeName": "dueAt", "AttributeType": "N"}])
                indexes["GlobalSecondaryIndexes"] = [{
                    "IndexName": "DueAlerts",
                    "KeySchema": [{"AttributeName": "queue", "KeyType": "HASH"},
                                  {"AttributeName": "dueAt", "KeyType": "RANGE"}],
                    "Projection": {"ProjectionType": "KEYS_ONLY"},
                }]
            if name == "Trips":
                fields.extend([{"AttributeName": "mode", "AttributeType": "S"},
                               {"AttributeName": "nextPollEpoch", "AttributeType": "N"}])
                indexes["GlobalSecondaryIndexes"] = [{
                    "IndexName": "DueTrips",
                    "KeySchema": [{"AttributeName": "mode", "KeyType": "HASH"},
                                  {"AttributeName": "nextPollEpoch", "KeyType": "RANGE"}],
                    "Projection": {"ProjectionType": "KEYS_ONLY"},
                }]
            db.create_table(TableName=name, KeySchema=keys, AttributeDefinitions=fields,
                            BillingMode="PAY_PER_REQUEST", **indexes)
        sns = boto3.client("sns")
        topic = sns.create_topic(Name="demo")["TopicArn"]
        monkeypatch.setenv("ALERT_TOPIC_ARN", topic)
        monkeypatch.setenv("ALERT_COOLDOWN_SECONDS", "0")
        monkeypatch.setenv("ALERT_EMAIL_HASHES", ",".join(app.email_digest(e) for e in
                           ("rider+1@example.org", "rider2@example.org", "rider@example.org")))
        app.seed_handler({}, None)
        monkeypatch.setattr(app, "invoke_evaluate", app.evaluate)
        yield sns, topic


def as_user(request, principal="test-rider"):
    """Inject a test identity at the gateway boundary, never in a client header."""
    return {**request, "requestContext": {"authorizer": {"principalId": principal}}}


def event(data, action=None):
    return as_user({"body": json.dumps(data), "pathParameters": {"action": action}})


def read_event(trip_id):
    return as_user({"pathParameters": {"tripId": trip_id}})


def new_trip(**options):
    t = app.now()
    result = app.create_handler(event({"leg1": {"train": "L1", "scheduledArrivalEpoch": t + 600},
                                      "leg2": {"train": "L2", "scheduledDepartureEpoch": t + 1800},
                                      "riderProfile": "normal", **options}), None)
    assert result["statusCode"] == 200
    return json.loads(result["body"])


def sim(trip_id, action, **data):
    result = app.simulator_handler(event({"tripId": trip_id, **data}, action), None)
    assert result["statusCode"] == 200, result
    return json.loads(result["body"])


@pytest.fixture
def clock(monkeypatch):
    # Start one second before a minute boundary.
    value = [1_800_000_059]
    monkeypatch.setattr(app, "now", lambda: value[0])
    return value


@pytest.fixture
def publish(resources, monkeypatch):
    monkeypatch.setenv("ENABLE_EMAIL_ALERTS", "true")
    sns, _ = resources
    real_client = boto3.client
    monkeypatch.setattr(sns, "publish", Mock(wraps=sns.publish))
    monkeypatch.setattr(app.boto3, "client", lambda name, *a, **k: sns if name == "sns" else real_client(name, *a, **k))
    return sns.publish


def test_demo_flow(publish, clock):
    trip = new_trip()
    tid = trip["tripId"]
    assert trip["state"] == "CLEAR"
    assert sim(tid, "delay", addMinutes=12)["state"] == "CLEAR"
    clock[0] += 1
    assert app.poller({}, None)["processed"] == 0
    assert app.trip_by_id(tid)["state"] == "CLEAR"
    clock[0] += 59
    assert app.poller({}, None)["processed"] == 1
    assert app.trip_by_id(tid)["state"] == "AMBER"
    assert sim(tid, "delay", addMinutes=15)["state"] == "RED"
    assert app.trip_by_id(tid)["nextPollEpoch"] == clock[0] + 300
    assert sim(tid, "delay", addMinutes=0)["state"] == "RED"
    sent = [json.loads(call.kwargs["Message"]) for call in publish.call_args_list]
    assert [m["state"] for m in sent] == ["AMBER", "RED"]
    assert all("riderProfile" not in m and "Simulation only" in m["message"] for m in sent)
    for call in publish.call_args_list:
        assert call.kwargs["MessageAttributes"]["tripId"] == {"DataType": "String", "StringValue": tid}


def test_simulated_sns_message_gives_calm_specific_guidance(publish, clock):
    tid = new_trip()["tripId"]
    sim(tid, "delay", addMinutes=27)
    body = json.loads(publish.call_args.kwargs["Message"])
    text = body["message"]
    assert text.startswith("Simulation only.")
    assert "RED" in text and f'{body["pMiss"]:.0%}' in text
    assert "Report age is 0 min" in text and "stale" in text
    assert "L3 on" in text and "(platform 2)" in text
    assert "L4 on" in text and "(platform 1)" in text and "IST" in text
    assert "Take your time" in text and "station staff" in text
    assert "run" not in text.lower()
    for count in (0, 1):
        snapshot = {**body, "dataStale": True, "dataAgeMin": 8, "nextServices": body["nextServices"][:count]}
        event = app.alert_message(snapshot, body, "CLEAR")
        stale = json.loads(event["message"])["message"]
        assert "8 min" in stale and "report is stale" in stale and "run" not in stale.lower()
        assert "L4 on" not in stale and ("L3 on" in stale) == bool(count)


def test_freeze_and_reset(resources):
    trip = new_trip()
    tid = trip["tripId"]
    sim(tid, "freeze", freeze=True)
    frozen = app.cache_for(app.trip_by_id(tid))
    sim(tid, "delay", addMinutes=10)
    assert app.cache_for(app.trip_by_id(tid)) == frozen
    assert sim(tid, "freeze", freeze=False)["leg1"]["delayMin"] == 10
    assert sim(tid, "reset")["leg1"]["delayMin"] == 0


def test_onward_delay_rescues_connection_and_resets(resources, clock):
    trip = new_trip()
    tid = trip["tripId"]
    planned_dep = trip["leg2"]["depEpoch"]
    assert trip["leg2"]["delayMin"] == 0
    assert trip["simulation"] == {"frozen": False, "patchy": False}
    assert sim(tid, "delay", addMinutes=27)["state"] == "RED"
    rescued = sim(tid, "delay", addMinutes=30, leg="L2")
    assert rescued["state"] == "CLEAR"
    assert rescued["leg2"]["delayMin"] == 30
    assert rescued["leg2"]["depEpoch"] == planned_dep + 1800
    assert sim(tid, "delay", addMinutes=-60, leg="L2")["leg2"]["delayMin"] == 0
    assert sim(tid, "delay", addMinutes=120, leg="L2")["leg2"]["delayMin"] == 120
    assert sim(tid, "delay", addMinutes=90, leg="L2")["leg2"]["delayMin"] == 180
    for bad in ("L3", "", None, 2):
        res = app.simulator_handler(event({"tripId": tid, "addMinutes": 5, "leg": bad}, "delay"), None)
        assert res["statusCode"] == 400
    reset = sim(tid, "reset")
    assert reset["leg2"]["delayMin"] == 0
    assert reset["leg2"]["depEpoch"] == planned_dep


def test_patchy_updates_drop_reports_and_reset(resources, clock, monkeypatch):
    from simulated_feed import PATCHY_DROP_PROB, SimulatedFeed
    import simulated_feed
    trip = new_trip()
    tid = trip["tripId"]
    # First report is never dropped even if patchy is on.
    trip_doc = app.trip_by_id(tid)
    trip_doc["patchy"] = True
    rng_drop = Mock()
    rng_drop.random.return_value = PATCHY_DROP_PROB - 0.01
    first = SimulatedFeed().report(trip_doc, clock[0], app.station_for(trip_doc), {}, rng=rng_drop)
    assert first["lastReportEpoch"] == clock[0]
    dropped = SimulatedFeed().report(trip_doc, clock[0] + 60, app.station_for(trip_doc), first, rng=rng_drop)
    assert dropped is first
    rng_keep = Mock()
    rng_keep.random.return_value = PATCHY_DROP_PROB
    kept = SimulatedFeed().report(trip_doc, clock[0] + 60, app.station_for(trip_doc), first, rng=rng_keep)
    assert kept is not first and kept["lastReportEpoch"] == clock[0] + 60

    enabled = sim(tid, "freeze", freeze=False, patchy=True)
    assert enabled["simulation"] == {"frozen": False, "patchy": True}
    # Omitting patchy leaves the existing flag unchanged.
    still_patchy = sim(tid, "freeze", freeze=False)
    assert still_patchy["simulation"] == {"frozen": False, "patchy": True}
    for bad in ("yes", 1, None):
        res = app.simulator_handler(event({"tripId": tid, "freeze": False, "patchy": bad}, "freeze"), None)
        assert res["statusCode"] == 400

    monkeypatch.setattr(simulated_feed.random, "random", lambda: 0.1)
    before = app.cache_for(app.trip_by_id(tid))
    clock[0] += 120
    # Scheduled refresh can still drop; the old report and timestamp remain.
    assert app.poller({}, None)["processed"] == 1
    assert app.cache_for(app.trip_by_id(tid)) == before
    assert app.view(app.trip_by_id(tid), clock[0])["dataAgeMin"] == 2

    # Operator actions bypass random drops so a demo click always takes effect.
    after_action = sim(tid, "delay", addMinutes=10)
    assert after_action["leg1"]["delayMin"] == 10
    assert after_action["dataAgeMin"] == 0

    # Explicitly freezing still preserves the old report even for manual clicks.
    sim(tid, "freeze", freeze=True)
    frozen = app.cache_for(app.trip_by_id(tid))
    clock[0] += 60
    sim(tid, "delay", addMinutes=5)
    assert app.cache_for(app.trip_by_id(tid)) == frozen
    resumed = sim(tid, "freeze", freeze=False)
    assert resumed["leg1"]["delayMin"] == 15
    assert resumed["dataAgeMin"] == 0
    assert resumed["simulation"]["patchy"] is True

    reset = sim(tid, "reset")
    assert reset["simulation"] == {"frozen": False, "patchy": False}


def test_reset_after_arrival_rebases_both_legs_and_ttls(resources, clock):
    tid = new_trip()["tripId"]
    for delay in (601, 900):
        clock[0] += delay
        app.evaluate(tid)
        assert app.trip_by_id(tid)["completed"]
        reset = sim(tid, "reset")
        assert reset["state"] == "CLEAR"
        assert reset["leg1"]["etaEpoch"] == clock[0] + 600
        assert reset["leg2"]["depEpoch"] == clock[0] + 1800
        assert reset["leg1"]["positionKm"] == 0
        trip = app.trip_by_id(tid)
        assert trip["createdAt"] == clock[0] and not trip["completed"]
        assert app.cache_for(trip)["expiresAt"] == trip["expiresAt"] == clock[0] + 1800 + 7200
        assert sim(tid, "delay", addMinutes=1)["leg1"]["delayMin"] == 1


def test_frozen_feed_age_alone_can_trigger_amber(publish, clock):
    tid = new_trip()["tripId"]
    sim(tid, "freeze", freeze=True)
    start = clock[0]
    assert app.evaluate(tid, start + 299)["dataStale"] is False
    assert app.evaluate(tid, start + 300)["dataStale"] is True
    assert app.evaluate(tid, start + 20 * 60)["state"] == "CLEAR"
    assert app.evaluate(tid, start + 21 * 60)["state"] == "AMBER"
    alert = json.loads(publish.call_args.kwargs["Message"])
    assert "stale" in alert["message"] and alert["dataAgeMin"] == 21


def test_remaining_stops_follow_inbound_position(resources, clock, monkeypatch):
    tid = new_trip()["tripId"]
    assess = Mock(wraps=app.assess)
    monkeypatch.setattr(app, "assess", assess)
    for elapsed in (0, 300, 550, 600):
        clock[0] = int(app.trip_by_id(tid)["createdAt"]) + elapsed
        sim(tid, "delay", addMinutes=0)
    assert [call.args[3] for call in assess.call_args_list] == [3, 2, 1, 0]


def test_contract_mock_and_errors(resources):
    result = app.state_handler(read_event("mock"), None)
    assert json.loads(result["body"])["state"] == "AMBER"
    missing = app.state_handler(read_event("unknown"), None)
    assert missing["statusCode"] == 404
    invalid = app.create_handler(event({"riderProfile": "unknown"}), None)
    assert invalid["statusCode"] == 400


def test_subscriptions_filter_by_trip_and_keep_email_out_of_snapshots(resources, publish, clock):
    sns, topic = resources
    new_trip()
    assert sns.list_subscriptions_by_topic(TopicArn=topic)["Subscriptions"] == []
    first = new_trip(email="rider+1@example.org")
    second = new_trip(email="rider2@example.org")
    third = new_trip(email="rider+1@example.org")
    assert "rider+1" not in json.dumps(first)
    assert "rider+1" not in app.encode(app.trip_by_id(first["tripId"]))
    policies = {}
    for sub in sns.list_subscriptions_by_topic(TopicArn=topic)["Subscriptions"]:
        assert sub["Protocol"] == "email"
        attrs = sns.get_subscription_attributes(SubscriptionArn=sub["SubscriptionArn"])["Attributes"]
        policies[sub["Endpoint"]] = json.loads(attrs["FilterPolicy"])
    assert policies == {
        "rider+1@example.org": {"tripId": [first["tripId"], third["tripId"]]},
        "rider2@example.org": {"tripId": [second["tripId"]]},
    }
    sim(second["tripId"], "delay", addMinutes=27)
    assert publish.call_args.kwargs["MessageAttributes"]["tripId"]["StringValue"] == second["tripId"]
    assert "rider2@" not in publish.call_args.kwargs["Message"]


def test_invalid_or_failed_subscription_does_not_create_trip(resources, monkeypatch, clock):
    monkeypatch.setenv("ENABLE_EMAIL_ALERTS", "true")
    sns, topic = resources
    payload = {"leg1": {"train": "L1", "scheduledArrivalEpoch": clock[0] + 600},
               "leg2": {"train": "L2", "scheduledDepartureEpoch": clock[0] + 1800}}
    for invalid in ("", None, 42, "rider@", "rider@.org", "a@b.org\ncc: b@c.org", "a" * 65 + "@example.org"):
        result = app.create_handler(event({**payload, "email": invalid}), None)
        assert result["statusCode"] == 400
    assert sns.list_subscriptions_by_topic(TopicArn=topic)["Subscriptions"] == []
    monkeypatch.setattr(sns, "subscribe", Mock(side_effect=ClientError({"Error": {"Code": "InternalError"}}, "Subscribe")))
    monkeypatch.setattr(app.boto3, "client", lambda name: sns)
    result = app.create_handler(event({**payload, "email": "rider@example.org"}), None)
    assert result["statusCode"] == 503 and "rider@" not in result["body"]
    assert app.table("TRIPS_TABLE").scan()["Count"] == 0


def test_poller_uses_due_index_and_retires_expired_trips(resources, clock, monkeypatch):
    expired = new_trip()["tripId"]
    clock[0] += 10_000
    due = new_trip()["tripId"]
    trips = app.table("TRIPS_TABLE")
    query = Mock(wraps=trips.query)
    monkeypatch.setattr(trips, "query", query)
    monkeypatch.setattr(trips, "scan", Mock(side_effect=AssertionError("unexpected table scan")))
    table = app.table
    monkeypatch.setattr(app, "table", lambda name: trips if name == "TRIPS_TABLE" else table(name))
    monkeypatch.setattr(app, "invoke_evaluate", Mock(side_effect=AssertionError("unexpected Lambda invocation")))
    assert app.poller({}, None) == {"processed": 1}
    assert query.call_args.kwargs["IndexName"] == "DueTrips"
    assert "nextPollEpoch" not in app.trip_by_id(expired)
    assert app.trip_by_id(due)["nextPollEpoch"] == clock[0] + 60
    clock[0] += 601
    assert app.poller({}, None) == {"processed": 1}
    assert "nextPollEpoch" not in app.trip_by_id(due)
    assert app.poller({}, None) == {"processed": 0}


def test_adaptive_poll(resources):
    trip = new_trip()
    tid = trip["tripId"]
    assert app.poller({}, None)["processed"] == 1
    stored = app.trip_by_id(tid)
    assert 50 <= int(stored["nextPollEpoch"]) - app.now() <= 60
    assert app.poller({}, None)["processed"] == 0


def test_poller_lease_blocks_overlap_and_recovers_after_timeout(resources, clock):
    tid = new_trip()["tripId"]
    lease = {"trainKey": "__poller__", "leaseId": "previous", "expiresAt": clock[0] + 45}
    app.save("FEED_TABLE", lease)
    assert app.poller({}, None) == {"processed": 0}
    assert app.trip_by_id(tid)["version"] == 0
    assert app.load("FEED_TABLE", {"trainKey": "__poller__"}) == lease
    clock[0] += 45
    assert app.poller({}, None) == {"processed": 1}
    assert app.load("FEED_TABLE", {"trainKey": "__poller__"}) is None


def test_poller_releases_lease_on_exception(resources, monkeypatch):
    monkeypatch.setattr(app, "poll_due_trips", Mock(side_effect=RuntimeError("failed tick")))
    with pytest.raises(RuntimeError, match="failed tick"):
        app.poller({}, None)
    assert app.load("FEED_TABLE", {"trainKey": "__poller__"}) is None


def test_far_poll_uses_five_minutes(resources):
    t = app.now()
    trip = app.create({"leg1": {"train": "L1", "scheduledArrivalEpoch": t + 3600},
                       "leg2": {"train": "L2", "scheduledDepartureEpoch": t + 4800}}, owner="principal:test-rider")
    app.poller({}, None)
    assert 290 <= int(app.trip_by_id(trip["tripId"])["nextPollEpoch"]) - app.now() <= 300


def test_cooldown_delivers_escalated_red_immediately_once(publish, clock, monkeypatch):
    monkeypatch.setenv("ALERT_COOLDOWN_SECONDS", "300")
    tid = new_trip()["tripId"]
    sim(tid, "delay", addMinutes=12)
    clock[0] += 59
    assert sim(tid, "delay", addMinutes=0)["state"] == "CLEAR"
    clock[0] += 1
    sim(tid, "delay", addMinutes=0)
    amber = app.trip_by_id(tid)
    assert amber["state"] == "AMBER" and amber["lastAlertEpoch"] == clock[0]
    clock[0] += 1
    sim(tid, "delay", addMinutes=15)
    red = app.trip_by_id(tid)
    assert red["state"] == red["lastAlertState"] == "RED"
    assert "pendingAlert" not in red and red["lastAlertEpoch"] == clock[0]
    assert publish.call_count == 2
    # A changed itinerary at the same severity still waits for cooldown.
    sim(tid, "delay", addMinutes=30)
    assert app.trip_by_id(tid)["pendingAlert"]["state"] == "RED" and publish.call_count == 2
    clock[0] += 300
    app.evaluate(tid)
    delivered = app.trip_by_id(tid)
    assert "pendingAlert" not in delivered and delivered["lastAlertEpoch"] == clock[0]
    clock[0] += 301
    app.evaluate(tid)
    assert publish.call_count == 3


def test_outbox_retries_after_arrival_without_reopening_the_trip(publish, clock, monkeypatch):
    monkeypatch.setenv("ALERT_COOLDOWN_SECONDS", "3000")
    tid = new_trip()["tripId"]
    sim(tid, "delay", addMinutes=12)
    clock[0] += 60
    sim(tid, "delay", addMinutes=0)
    amber = app.trip_by_id(tid)
    clock[0] += 2200
    publish.side_effect = ClientError({"Error": {"Code": "InternalError"}}, "Publish")
    result = app.simulator_handler(event({"tripId": tid, "addMinutes": 15}, "delay"), None)
    assert result["statusCode"] == 200  # Simulator change and alert are committed.
    failed = app.trip_by_id(tid)
    assert failed["lastAlertState"] == "AMBER" and failed["lastAlertEpoch"] == amber["lastAlertEpoch"]
    assert failed["pendingAlert"]["state"] == "RED" and failed["completed"]
    assert "nextPollEpoch" not in failed
    publish.side_effect = None
    clock[0] += 60
    assert app.poller({}, None)["processed"] == 0
    delivered = app.trip_by_id(tid)
    assert delivered["completed"] and "pendingAlert" not in delivered
    attempts = [json.loads(call.kwargs["Message"]) for call in publish.call_args_list]
    assert [msg["state"] for msg in attempts] == ["AMBER", "RED", "RED"]
    assert attempts[1]["eventId"] == attempts[2]["eventId"]


def test_publish_failure_cannot_overwrite_concurrent_reset(publish, clock):
    tid = new_trip()["tripId"]

    def reset_during_send(**kwargs):
        sim(tid, "reset")
        raise ClientError({"Error": {"Code": "InternalError"}}, "Publish")

    publish.side_effect = reset_during_send
    result = app.simulator_handler(event({"tripId": tid, "addMinutes": 27}, "delay"), None)
    assert result["statusCode"] == 200  # Simulator change and alert are committed.
    trip = app.trip_by_id(tid)
    assert trip["state"] == trip["lastAlertState"] == "CLEAR"
    assert "pendingAlert" not in trip
    clock[0] += 60
    app.poller({}, None)
    assert publish.call_count == 1
    key = {"eventId": json.loads(publish.call_args.kwargs["Message"])["eventId"]}
    assert app.load("ALERT_OUTBOX_TABLE", key)["status"] == "CANCELLED"


def test_corridor_geometry_matches_seed_and_mock(resources):
    mock = json.loads(app.state_handler(read_event("mock"), None)["body"])
    distances = {code: float(app.load("STATIONS_TABLE", {"stationId": code})["distanceKm"])
                 for code in ("UBL", "SBC")}
    assert app.INBOUND_STOPS_KM[-1] == distances["UBL"] == 142.107
    assert mock["interchange"]["distanceKm"] == mock["leg2"]["positionKm"] == distances["UBL"]
    assert mock["leg2"]["destinationDistanceKm"] == distances["SBC"] == 611.694


def test_mock_matches_shared_contract():
    from pathlib import Path
    expected = json.loads((Path(__file__).parents[1] / "contract" / "trip-state.example.json").read_text())
    result = app.state_handler(read_event("mock"), None)
    assert json.loads(result["body"]) == expected


def test_india_trip_survives_simulation_and_reset(resources, clock):
    route = {"originId": "NDLS", "interchangeId": "HWH", "destinationId": "MAS"}
    trip = new_trip(**route)
    assert trip["route"] == route
    assert trip["interchange"]["station"] == "Howrah Junction"
    assert 1250 < trip["interchange"]["distanceKm"] < 1350
    assert trip["nextServices"] == []
    delayed = sim(trip["tripId"], "delay", addMinutes=28)
    assert delayed["state"] == "RED"
    assert delayed["route"] == route
    assert delayed["nextServices"] == []
    clock[0] += 3600
    reset = sim(trip["tripId"], "reset")
    assert reset["route"] == route
    assert reset["leg1"]["etaEpoch"] == clock[0] + 600


@pytest.mark.parametrize("options", [{"interchangeId": "ZZZZZZ"}, {"destinationId": 3},
                                     {"originId": "UBL"}, {"interchangeId": None}])
def test_rejects_invalid_or_repeated_stations(resources, options):
    t = app.now()
    result = app.create_handler(event({"leg1": {"train": "L1", "scheduledArrivalEpoch": t + 600},
                                      "leg2": {"train": "L2", "scheduledDepartureEpoch": t + 1800},
                                      **options}), None)
    assert result["statusCode"] == 400
    assert app.table("TRIPS_TABLE").scan()["Count"] == 0


def test_legacy_route_defaults(resources):
    trip = app.trip_by_id(new_trip()["tripId"])
    del trip["originId"], trip["destinationId"]
    snapshot = app.view(trip)
    assert snapshot["route"] == app.DEMO_ROUTE
    assert snapshot["interchange"] == {"station": "Hubballi", "distanceKm": 142.107}


def valid_request():
    return {"leg1": {"train": "L1", "scheduledArrivalEpoch": app.now() + 600},
            "leg2": {"train": "L2", "scheduledDepartureEpoch": app.now() + 1800}}


def test_no_sns_by_default(resources, monkeypatch, clock):
    client = Mock(side_effect=AssertionError("Unexpected AWS client"))
    monkeypatch.setattr(app.boto3, "client", client)
    result = app.create_handler(event({**valid_request(), "email": "demo@example.org"}), None)
    assert result["statusCode"] == 400 and "disabled" in result["body"]
    assert app.table("TRIPS_TABLE").scan()["Count"] == 0
    tid = new_trip()["tripId"]
    assert sim(tid, "delay", addMinutes=27)["state"] == "RED"
    clock[0] += 301
    assert app.poller({}, None)["processed"] == 1
    trip = app.trip_by_id(tid)
    assert "pendingAlert" not in trip and "lastAlertId" not in trip
    client.assert_not_called()


def test_user_mode_enforces_signer_and_ownership(resources, monkeypatch, clock):
    direct_trip = new_trip()["tripId"]
    signer = "arn:aws:sts::123456789012:assumed-role/fog-proxy"
    monkeypatch.setenv("TRUSTED_PROXY_ROLE_ARN", signer)
    monkeypatch.setenv("ENABLE_EMAIL_ALERTS", "true")
    monkeypatch.setenv("REQUIRE_UNIQUE_IDENTITY", "true")
    alice, bob = "a" * 32, "b" * 32

    def signed(request, subject=alice):
        return {**request, "headers": {"X-Fog-Subject": bob, "Authorization": "Basic private-fixture"},
                "multiValueHeaders": {"x-fog-subject": [bob]},
                "requestContext": {"identity": {"userArn": signer + "/fog-" + subject}}}

    request = signed(event({**valid_request(), "ownerId": bob}))
    assert app.create_handler(event(valid_request()), None)["statusCode"] == 401
    for caller in (signer + "/session", signer + "-other/fog-" + alice, signer + "/fog-short",
                   signer + "/fog-" + alice + "/extra"):
        forged = {**request, "requestContext": {"identity": {"userArn": caller}}}
        assert app.create_handler(forged, None)["statusCode"] == 403
    # The correct signer needs no client headers, even when creating a trip.
    request.pop("headers")
    request.pop("multiValueHeaders")
    email_request = signed(event({**valid_request(), "email": "demo@example.org"}))
    assert app.create_handler(email_request, None)["statusCode"] == 400
    result = app.create_handler(request, None)
    assert result["statusCode"] == 200 and alice not in result["body"]
    assert json.loads(result["body"])["riderProfile"] == "normal"
    tid = json.loads(result["body"])["tripId"]
    assert app.trip_by_id(tid)["ownerId"] == "proxy:" + alice
    read = {"pathParameters": {"tripId": tid}}
    assert app.state_handler(signed(read), None)["statusCode"] == 200
    assert app.state_handler(signed(read, bob), None)["statusCode"] == 403
    assert app.state_handler(signed(read_event(direct_trip)), None)["statusCode"] == 403
    for action in ("reset", "freeze", "delay"):
        change = event({"tripId": tid, "addMinutes": 27, "freeze": True}, action)
        assert app.simulator_handler(signed(change, bob), None)["statusCode"] == 403
    assert app.trip_by_id(tid)["version"] == 0
    assert app.simulator_handler(signed(change), None)["statusCode"] == 200
    assert app.trip_by_id(tid)["ownerId"] == "proxy:" + alice
    monkeypatch.delenv("TRUSTED_PROXY_ROLE_ARN")
    assert app.state_handler(read, None)["statusCode"] == 401


def protected_requests(tid):
    yield app.state_handler, read_event(tid)
    yield app.simulator_handler, event({"tripId": tid, "addMinutes": 12}, "delay")
    yield app.simulator_handler, event({"tripId": tid, "freeze": True}, "freeze")
    yield app.simulator_handler, event({"tripId": tid}, "reset")


def test_owner_can_read_and_simulate_without_exposing_or_replacing_owner(resources, clock):
    trip = new_trip(ownerId="someone-else")
    tid = trip["tripId"]
    assert app.trip_by_id(tid)["ownerId"] == "principal:test-rider"
    assert "ownerId" not in trip
    for handler, request in protected_requests(tid):
        result = handler(request, None)
        assert result["statusCode"] == 200
        assert "ownerId" not in json.loads(result["body"])
        assert app.trip_by_id(tid)["ownerId"] == "principal:test-rider"


def test_non_owner_cannot_read_or_change_trip(resources, clock):
    tid = new_trip()["tripId"]
    before = app.trip_by_id(tid)
    feed = app.cache_for(before)
    for handler, request in protected_requests(tid):
        other = as_user(request, "other-rider")
        other["headers"] = {"X-Fog-Subject": before["ownerId"]}
        assert handler(other, None)["statusCode"] == 403
    assert app.trip_by_id(tid) == before
    assert app.cache_for(before) == feed


def test_missing_identity_cannot_create_read_or_simulate(resources, monkeypatch):
    tid = new_trip()["tripId"]
    load = Mock(side_effect=AssertionError("Unauthenticated access reached storage"))
    monkeypatch.setattr(app, "load", load)
    requests = [(app.create_handler, event({**valid_request(), "ownerId": "forged"})),
                (app.state_handler, read_event("mock")), *protected_requests(tid)]
    for handler, request in requests:
        request.pop("requestContext")
        request["headers"] = {"X-Fog-Subject": "forged", "X-Test-User": "test-rider"}
        assert handler(request, None)["statusCode"] == 401
    load.assert_not_called()


def test_legacy_trip_cannot_be_claimed_by_first_reader_or_simulator(resources, clock):
    tid = new_trip()["tripId"]
    legacy = app.trip_by_id(tid)
    del legacy["ownerId"]
    app.save("TRIPS_TABLE", legacy)
    for handler, request in protected_requests(tid):
        assert handler(request, None)["statusCode"] == 403
    assert app.trip_by_id(tid) == legacy


def test_authorizer_subject_takes_precedence_over_shared_principal(resources):
    def with_claims(request, subject, issuer="test-provider"):
        claims = {"iss": issuer, "sub": subject}
        auth = {"principalId": "shared", "jwt": {"claims": claims}}
        return {**request, "requestContext": {"authorizer": auth}}

    result = app.create_handler(with_claims(event(valid_request()), "alice"), None)
    tid = json.loads(result["body"])["tripId"]
    read = read_event(tid)
    assert app.state_handler(with_claims(read, "alice"), None)["statusCode"] == 200
    assert app.state_handler(with_claims(read, "bob"), None)["statusCode"] == 403
    assert app.state_handler(with_claims(read, "alice", "other-provider"), None)["statusCode"] == 403


def test_empty_or_malformed_gateway_identity_is_unauthenticated(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_ROLE_ARN", raising=False)
    for context in (None, {}, {"identity": "test"}, {"authorizer": {"principalId": " "}},
                    {"authorizer": {"claims": []}}, {"identity": {"userArn": 42}}):
        request = {"pathParameters": {"tripId": "mock"}, "requestContext": context}
        assert app.state_handler(request, None)["statusCode"] == 401


def test_iam_request_context_supplies_owner_when_no_authorizer(resources):
    arn = "arn:aws:iam::123456789012:user/demo"
    context = {"identity": {"userArn": arn}}
    result = app.create_handler({**event(valid_request()), "requestContext": context}, None)
    assert result["statusCode"] == 200
    tid = json.loads(result["body"])["tripId"]
    assert app.trip_by_id(tid)["ownerId"] == "iam:" + arn
    assert app.state_handler({**read_event(tid), "requestContext": context}, None)["statusCode"] == 200
    assert app.state_handler(as_user(read_event(tid), arn), None)["statusCode"] == 403


@pytest.mark.parametrize("source", ["claims", "jwt"])
def test_strict_authorizer_ignores_client_identity(resources, monkeypatch, source, caplog):
    monkeypatch.setenv("REQUIRE_UNIQUE_IDENTITY", "true")

    def gateway(request, subject):
        claims = {"iss": "fixture-issuer", "sub": subject}
        auth = {"claims": claims} if source == "claims" else {"jwt": {"claims": claims}}
        return {**request, "requestContext": {"authorizer": {**auth, "principalId": "shared"},
                "identity": {"user": "shared"}}, "headers": {"Authorization": "Basic private-fixture",
                "X-Fog-Subject": "forged", "X-Forwarded-User": "forged", "X-Owner-Id": "forged"},
                "multiValueHeaders": {"x-fog-subject": ["forged"]}}

    payload = {**valid_request(), "ownerId": "forged", "requestContext": {"authorizer": {"principalId": "forged"}}}
    result = app.create_handler(gateway(event(payload), "first"), None)
    assert result["statusCode"] == 200
    tid = json.loads(result["body"])["tripId"]
    assert app.trip_by_id(tid)["ownerId"] == 'sub:["fixture-issuer", "first"]'
    assert app.state_handler(gateway(read_event(tid), "first"), None)["statusCode"] == 200
    for handler, request in protected_requests(tid):
        assert handler(gateway(request, "forged"), None)["statusCode"] == 403
    assert "private-fixture" not in caplog.text


@pytest.mark.parametrize("context", [
    {"authorizer": {"principalId": "gateway"}},
    {"identity": {"user": "gateway"}},
    {"identity": {"userArn": "arn:aws:sts::123456789012:assumed-role/test/session"}},
    {"authorizer": {"claims": {"sub": "unscoped"}}},
    {"authorizer": {"claims": {"iss": "fixture", "sub": "shared"}}},
])
def test_strict_mode_rejects_demo_identities_before_storage(resources, monkeypatch, context):
    request = {**event(valid_request()), "requestContext": context}
    assert app.create_handler(request, None)["statusCode"] == 200
    monkeypatch.setenv("REQUIRE_UNIQUE_IDENTITY", "true")
    storage = Mock(side_effect=AssertionError("reached storage"))
    monkeypatch.setattr(app, "load", storage)
    for handler, req in [(app.create_handler, request), (app.planner_handler, request), *protected_requests("t")]:
        assert handler({**req, "requestContext": context}, None)["statusCode"] == 403
    storage.assert_not_called()


@pytest.mark.parametrize("auth", [
    {"claims": {"sub": ""}}, {"claims": {"sub": "a\nb"}}, {"claims": {"sub": 7}},
    {"claims": {"iss": [], "sub": "a"}}, {"jwt": {"claims": {"iss": "issuer"}}},
    {"jwt": None}, {"principalId": "Basic private-fixture"},
])
def test_bad_claims_never_downgrade_to_shared_identity(resources, auth):
    request = read_event("mock")
    request["requestContext"] = {"authorizer": {"principalId": "fallback", **auth}, "identity": {"user": "fallback"}}
    assert app.state_handler(request, None)["statusCode"] == 401


def test_contradictory_claims_are_forbidden(resources):
    claims = {"iss": "fixture", "sub": "first"}
    auth = {"claims": claims, "jwt": {"claims": {**claims, "sub": "second"}}}
    request = {**read_event("mock"), "requestContext": {"authorizer": auth}}
    assert app.state_handler(request, None)["statusCode"] == 403


def test_basic_and_forged_headers_never_establish_identity(resources, monkeypatch, caplog):
    monkeypatch.setenv("REQUIRE_UNIQUE_IDENTITY", "true")
    request = {"headers": {"authorization": "Basic private-fixture", "X-Fog-Subject": "f" * 32},
               "body": json.dumps({**valid_request(), "ownerId": "f" * 32})}
    assert app.create_handler(request, None)["statusCode"] == 401
    assert "private-fixture" not in caplog.text


def test_expired_trip_cannot_be_read_or_reset_before_ttl_cleanup(resources, clock):
    tid = new_trip()["tripId"]
    clock[0] = int(app.trip_by_id(tid)["expiresAt"])
    assert app.state_handler(read_event(tid), None)["statusCode"] == 404
    assert app.simulator_handler(event({"tripId": tid}, "reset"), None)["statusCode"] == 404
    assert app.trip_by_id(tid)["version"] == 0


def test_invalid_payloads_and_internal_errors_are_sanitized(resources, monkeypatch):
    for raw in ("null", "[]", "{", " " * 16385, "[" * 1100):
        assert app.create_handler(as_user({"body": raw}), None)["statusCode"] == 400
    for bad in ({"riderProfile": []}, {"mode": "live"}, {"leg1": []},
                {"leg1": {"train": "  ", "scheduledArrivalEpoch": app.now() + 600}},
                {"leg1": {"train": "L1", "scheduledArrivalEpoch": app.now() + 600.5}}):
        assert app.create_handler(event({**valid_request(), **bad}), None)["statusCode"] == 400
    tid = new_trip()["tripId"]
    for value in (True, 2.5, "sensitive@example.org", None):
        result = app.simulator_handler(event({"tripId": tid, "addMinutes": value}, "delay"), None)
        assert result["statusCode"] == 400 and "sensitive" not in result["body"]
    assert app.trip_by_id(tid)["version"] == 0
    monkeypatch.setattr(app, "load", Mock(side_effect=KeyError("internal-secret")))
    result = app.state_handler(read_event(tid), None)
    assert result["statusCode"] == 500 and "internal-secret" not in result["body"]
    assert result["headers"]["Cache-Control"] == "no-store"


def test_red_eases_to_amber_then_clear_only_after_cooldown(publish, clock, monkeypatch):
    monkeypatch.setenv("ALERT_COOLDOWN_SECONDS", "300")
    t = clock[0]
    tid = new_trip(leg1={"train": "L1", "scheduledArrivalEpoch": t + 1200},
                   leg2={"train": "L2", "scheduledDepartureEpoch": t + 2400})["tripId"]
    assert sim(tid, "delay", addMinutes=27)["state"] == "RED"
    # 12 minutes is still above the Red exit threshold; 11 is Amber.
    assert sim(tid, "delay", addMinutes=-15)["state"] == "RED"
    assert sim(tid, "delay", addMinutes=-1)["state"] == "AMBER"
    pending = app.trip_by_id(tid)
    assert pending["lastAlertState"] == "RED"
    assert pending["pendingAlert"]["state"] == "AMBER"
    assert publish.call_count == 1
    clock[0] = t + 299
    assert sim(tid, "delay", addMinutes=0)["state"] == "AMBER"
    assert publish.call_count == 1
    clock[0] = t + 300
    assert sim(tid, "delay", addMinutes=0)["state"] == "AMBER"
    assert publish.call_count == 2

    assert sim(tid, "delay", addMinutes=-11)["state"] == "CLEAR"
    assert app.trip_by_id(tid)["pendingAlert"]["state"] == "CLEAR"
    clock[0] = t + 599
    assert sim(tid, "delay", addMinutes=0)["state"] == "CLEAR"
    assert publish.call_count == 2
    clock[0] = t + 600
    assert sim(tid, "delay", addMinutes=0)["state"] == "CLEAR"
    assert publish.call_count == 3
    # A renewed escalation must bypass even the cooldown after a recovery.
    assert sim(tid, "delay", addMinutes=27)["state"] == "RED"
    messages = [json.loads(call.kwargs["Message"]) for call in publish.call_args_list]
    assert [m["state"] for m in messages] == ["RED", "AMBER", "CLEAR", "RED"]
    assert messages[1]["previousState"] == "RED" and "decreased" in messages[1]["message"]
    assert messages[2]["previousState"] == "AMBER" and "recovered" in messages[2]["message"]
    sim(tid, "reset")
    assert publish.call_count == 4


def test_delay_flapping_does_not_publish_repeated_alerts_within_cooldown(publish, clock, monkeypatch):
    monkeypatch.setenv("ALERT_COOLDOWN_SECONDS", "300")
    t = clock[0]
    tid = new_trip()["tripId"]
    assert sim(tid, "delay", addMinutes=27)["state"] == "RED"
    for offset, minutes, expected in [(40, -27, "CLEAR"), (80, 27, "RED"),
                                      (120, -27, "CLEAR"), (160, 27, "RED"),
                                      (200, -27, "CLEAR")]:
        clock[0] = t + offset
        assert sim(tid, "delay", addMinutes=minutes)["state"] == expected
        stored = app.trip_by_id(tid)
        assert stored["lastAlertState"] == "RED"
        assert stored["lastAlertEpoch"] == t
        assert publish.call_count == 1
        if expected == "CLEAR":
            assert stored["pendingAlert"]["state"] == "CLEAR"
        else:
            # A queued recovery is invalid once risk returns to Red.
            assert "pendingAlert" not in stored

    clock[0] = t + 299
    assert sim(tid, "delay", addMinutes=0)["state"] == "CLEAR"
    assert publish.call_count == 1
    clock[0] = t + 300
    assert sim(tid, "delay", addMinutes=0)["state"] == "CLEAR"
    assert sim(tid, "delay", addMinutes=0)["state"] == "CLEAR"
    messages = [json.loads(call.kwargs["Message"]) for call in publish.call_args_list]
    assert [m["state"] for m in messages] == ["RED", "CLEAR"]
    assert messages[1]["previousState"] == "RED" and "recovered" in messages[1]["message"]


def test_red_recovery_to_clear_supersedes_queued_amber_notice(publish, clock, monkeypatch):
    monkeypatch.setenv("ALERT_COOLDOWN_SECONDS", "300")
    t = clock[0]
    tid = new_trip()["tripId"]
    assert sim(tid, "delay", addMinutes=27)["state"] == "RED"
    assert sim(tid, "delay", addMinutes=-16)["state"] == "AMBER"
    assert app.trip_by_id(tid)["pendingAlert"]["state"] == "AMBER"
    assert sim(tid, "delay", addMinutes=-11)["state"] == "CLEAR"
    assert app.trip_by_id(tid)["pendingAlert"]["state"] == "CLEAR"
    assert publish.call_count == 1
    # The scheduler publishes the latest valid recovery on an eligible poll.
    clock[0] = t + 300
    assert app.poller({}, None)["processed"] == 1
    assert app.trip_by_id(tid)["lastAlertState"] == "CLEAR"
    assert "pendingAlert" not in app.trip_by_id(tid)
    messages = [json.loads(call.kwargs["Message"]) for call in publish.call_args_list]
    assert [m["state"] for m in messages] == ["RED", "CLEAR"]
    assert messages[1]["previousState"] == "RED"


def test_clear_recovery_retries_same_event_and_supersedes_deferred_warning(publish, clock, monkeypatch):
    monkeypatch.setenv("ALERT_COOLDOWN_SECONDS", "300")
    tid = new_trip()["tripId"]
    sim(tid, "delay", addMinutes=60)
    sim(tid, "delay", addMinutes=-33)
    assert app.trip_by_id(tid)["pendingAlert"]["state"] == "RED"
    sim(tid, "delay", addMinutes=-27)
    pending = app.trip_by_id(tid)["pendingAlert"]
    assert pending["state"] == "CLEAR"
    assert publish.call_count == 1
    clock[0] += 300
    publish.side_effect = ClientError({"Error": {"Code": "InternalError"}}, "Publish")
    result = app.simulator_handler(event({"tripId": tid, "addMinutes": 0}, "delay"), None)
    assert result["statusCode"] == 200  # Simulator change and alert are committed.
    failed = app.trip_by_id(tid)
    assert failed["lastAlertState"] == "RED" and failed["pendingAlert"] == {**pending, "queued": True}
    publish.side_effect = None
    clock[0] += 60
    app.poller({}, None)
    app.evaluate(tid)
    messages = [json.loads(call.kwargs["Message"]) for call in publish.call_args_list]
    assert [m["state"] for m in messages] == ["RED", "CLEAR", "CLEAR"]
    assert messages[1]["eventId"] == messages[2]["eventId"] == pending["eventId"]


def test_no_recovery_for_a_warning_that_never_published(publish, clock):
    tid = new_trip()["tripId"]
    publish.side_effect = ClientError({"Error": {"Code": "InternalError"}}, "Publish")
    app.simulator_handler(event({"tripId": tid, "addMinutes": 27}, "delay"), None)
    publish.side_effect = None
    sim(tid, "delay", addMinutes=-27)
    assert publish.call_count == 1
    assert "pendingAlert" not in app.trip_by_id(tid)


def test_unapproved_recipient_gets_screen_only_trip_without_confirmation(resources, monkeypatch):
    sns, topic = resources
    monkeypatch.setenv("ENABLE_EMAIL_ALERTS", "true")
    monkeypatch.delenv("ALERT_EMAIL_HASHES")
    trip = new_trip(email="unapproved@example.org")
    assert trip["emailStatus"] == "unavailable"
    assert not sns.list_subscriptions_by_topic(TopicArn=topic)["Subscriptions"]
    assert "unapproved" not in app.encode(app.trip_by_id(trip["tripId"]))


def test_pending_subscription_accepts_more_trips_and_links_after_confirmation(resources, clock, monkeypatch):
    sns, topic = resources
    monkeypatch.setenv("ENABLE_EMAIL_ALERTS", "true")
    email = "rider@example.org"
    real_client = app.boto3.client
    monkeypatch.setattr(app.boto3, "client", lambda service: sns if service == "sns" else real_client(service))
    subscribe = Mock(wraps=sns.subscribe)
    monkeypatch.setattr(sns, "subscribe", subscribe)
    first = new_trip(email=email)
    assert first["emailStatus"] == "pending"
    with monkeypatch.context() as ctx:
        paginator = Mock()
        paginator.paginate.return_value = [{"Subscriptions": [
            {"Protocol": "email", "Endpoint": email, "SubscriptionArn": "PendingConfirmation"}
        ]}]
        ctx.setattr(sns, "get_paginator", Mock(return_value=paginator))
        second = new_trip(email=email)
        assert second["emailStatus"] == "pending"
        assert app.poller({}, None)["processed"] == 2
        assert "pendingEmailDigest" not in second and email not in app.encode(second)
    clock[0] += 60
    assert app.poller({}, None)["processed"] == 2
    assert subscribe.call_count == 1
    arn = sns.list_subscriptions_by_topic(TopicArn=topic)["Subscriptions"][0]["SubscriptionArn"]
    policy = json.loads(sns.get_subscription_attributes(SubscriptionArn=arn)["Attributes"]["FilterPolicy"])
    assert set(policy["tripId"]) == {first["tripId"], second["tripId"]}
    for trip in (first, second):
        stored = app.trip_by_id(trip["tripId"])
        assert stored["emailStatus"] == "subscribed" and "pendingEmailDigest" not in stored


def test_sharded_queries_include_legacy_and_paginate_independently(resources, clock, monkeypatch):
    table = app.table("TRIPS_TABLE")
    ids = [new_trip()["tripId"] for _ in range(4)]
    for tid, mode in zip(ids, ["simulated", "simulated#0", "simulated#0", "simulated#7"]):
        item = app.trip_by_id(tid)
        assert item["mode"] == app.poll_key(tid)
        assert app.view(item)["mode"] == "simulated"
        table.put_item(Item={**item, "mode": mode})
    original = table.query
    query = Mock(side_effect=lambda **kwargs: original(Limit=1, **kwargs))
    monkeypatch.setattr(table, "query", query)
    factory = app.table
    monkeypatch.setattr(app, "table", lambda name: table if name == "TRIPS_TABLE" else factory(name))
    assert app.poller({}, None) == {"processed": 4}
    assert query.call_count > app.POLL_SHARDS + 1
    assert app.trip_by_id(ids[0])["mode"] == app.poll_key(ids[0])
    assert app.poller({}, None) == {"processed": 0}
