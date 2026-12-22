"""Schema-based RailRadar fixtures; no real key, requests, or recorded data."""
import copy
from datetime import datetime
from unittest.mock import Mock
import boto3
import pytest
from moto import mock_aws
import app
from railradar import (FeedUnavailable, OnwardDisruption, ProviderError, Quota, RailRadarFeed,
                       RateLimited, between_options, map_live, onward_delay,
                       poll_interval, schedule_leg, scheduled_epoch)
from test_backend import resources, event, read_event, as_user

DAY = "2027-01-20"
T = scheduled_epoch(DAY, "10:00", 1)


def schedule(train, a, b, departure, arrival, day=1):
    return {"train": {"number": train}, "route": [
        {"station": {"code": a}, "isHalt": True, "sequence": 1, "distance": 10,
         "departure": departure, "departureDay": day, "platform": "2"},
        {"station": {"code": b}, "isHalt": True, "sequence": 2, "distance": 90,
         "arrival": arrival, "arrivalDay": day, "platform": "3"}]}


def report(train, delay=9, status="RUNNING", day=DAY):
    return {"trainNumber": train, "startDate": day, "status": status,
            "lastUpdatedAt": datetime.fromtimestamp(T - 30).astimezone().isoformat(),
            "isLive": True, "delayMinutes": 4,
            "currentLocation": {"sequence": 1, "distanceFromOriginKm": 34,
                                "isActualPosition": True},
            "route": [{"sequence": 1, "isHalt": True, "delayDeparture": 3, "distance": 10},
                      {"sequence": 2, "isHalt": True, "delayArrival": delay, "distance": 90}]}


def journey(train="12345"):
    return schedule_leg(schedule(train, "BGM", "UBL", "09:00", "10:30"),
                        train, DAY, "BGM", "UBL")


def option(train, a, b, departure, arrival, day=1):
    return {"train": {"number": train, "name": "Fixture train"},
            "from": {"code": a, "departure": departure, "day": day},
            "to": {"code": b, "arrival": arrival, "day": day}}


def test_live_mapper_preserves_report_and_prefers_stop():
    result = map_live(report("12345"), journey(), T)
    assert result["reportedDelayMin"] == 9
    assert result["etaEpoch"] == scheduled_epoch(DAY, "10:39", 1)
    assert result["lastReportEpoch"] == T - 30
    assert result["positionKm"] == 24
    assert result["stopsRemaining"] == 1 and result["positionIsLive"] is True


def test_live_mapper_null_delay_and_no_actual_fix():
    raw = report("12345", delay=None)
    raw["currentLocation"].pop("isActualPosition")
    assert map_live(raw, journey(), T)["reportedDelayMin"] == 4
    assert not map_live(raw, journey(), T)["positionIsLive"]
    raw["delayMinutes"] = None
    with pytest.raises(FeedUnavailable):
        map_live(raw, journey(), T)


@pytest.mark.parametrize("status", ["CANCELLED", "DIVERTED", "NOT_STARTED"])
def test_unavailable_train_is_not_clear(status):
    with pytest.raises(FeedUnavailable):
        map_live(report("12345", status=status), journey(), T)


def test_live_mapper_rejects_wrong_journey_and_skipped_stop():
    with pytest.raises(FeedUnavailable):
        map_live(report("12345", day="2027-01-19"), journey(), T)
    raw = report("12345")
    raw["route"][1]["status"] = "skipped"
    with pytest.raises(FeedUnavailable):
        map_live(raw, journey(), T)


def test_onward_uses_departure_delay():
    assert onward_delay(report("12345"), journey(), T) == (3, T - 30)


def test_boarding_day_is_not_source_day():
    result = between_options({"trains": [option("12345", "BGM", "UBL", "01:00", "03:30", 2)]}, DAY)[0]
    assert result["journeyDate"] == "2027-01-19"
    assert result["scheduledArrivalEpoch"] == scheduled_epoch(DAY, "03:30", 1)
    assert schedule_leg(schedule("12345", "BGM", "UBL", "01:00", "03:30", 2),
                        "12345", result["journeyDate"], "BGM", "UBL")["scheduledArrivalEpoch"] == result["scheduledArrivalEpoch"]


def test_poll_windows():
    assert poll_interval(T + 5401, T) == 0
    assert poll_interval(T + 5400, T) == 300
    assert poll_interval(T + 1800, T) == 120


@pytest.fixture
def cache(monkeypatch):
    with mock_aws():
        monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
        yield boto3.resource("dynamodb").create_table(
            TableName="FeedCache", KeySchema=[{"AttributeName":"trainKey", "KeyType":"HASH"}],
            AttributeDefinitions=[{"AttributeName":"trainKey", "AttributeType":"S"}],
            BillingMode="PAY_PER_REQUEST")


def adapter(cache, clock, transport, period="fixture-period", monthly=10):
    return RailRadarFeed(cache, Quota(cache, period, monthly, daily=monthly, minute=monthly),
                        "/test/secret", transport=transport, clock=lambda:clock[0],
                        secret=lambda:"fixture-only-not-a-real-key")


def test_shared_cache_and_failure_retains_original_report(cache):
    clock = [T]
    transport = Mock(return_value=(report("12345"), 100))
    a, b = adapter(cache, clock, transport), adapter(cache, clock, transport)
    raw = a.live("12345", DAY, 300)
    assert b.live("12345", DAY, 300) == raw
    assert transport.call_count == 1
    clock[0] += 120
    transport.side_effect = ProviderError(503)
    assert a.live("12345", DAY, 120) == raw
    assert transport.call_count == 3   # initial + one failed request + retry
    assert b.live("12345", DAY, 120) == raw
    assert transport.call_count == 3   # failure backoff shared
    assert map_live(raw, journey(), clock[0])["lastReportEpoch"] == T - 30


def test_schedule_cache_is_24_hours(cache):
    clock = [T]
    transport = Mock(return_value=(schedule("12345", "BGM", "UBL", "09:00", "10:30"), 100))
    feed = adapter(cache, clock, transport)
    feed.schedule("12345")
    clock[0] += 86399
    feed.schedule("12345")
    assert transport.call_count == 1
    clock[0] += 1
    feed.schedule("12345")
    assert transport.call_count == 2


def test_budget_guard_survives_process_recreation(cache):
    clock = [T]
    transport = Mock(return_value=({"train": {}}, 100))
    a = adapter(cache, clock, transport, monthly=2)
    a.schedule("12345")
    a.schedule("12346")
    clock[0] += 86401
    b = adapter(cache, clock, transport, monthly=2)
    with pytest.raises(RateLimited):
        b.schedule("12347")
    assert transport.call_count == 2


def test_provider_exhaustion_blocks_new_calls(cache):
    clock = [T]
    transport = Mock(return_value=({"train": {}}, 0))
    feed = adapter(cache, clock, transport)
    feed.schedule("12345")
    clock[0] += 86401
    with pytest.raises(RateLimited):
        adapter(cache, clock, transport).schedule("12346")
    assert transport.call_count == 1


def test_429_is_not_retried_and_circuit_is_shared(cache):
    clock = [T]
    transport = Mock(side_effect=ProviderError(429, remaining=10))
    with pytest.raises(ProviderError):
        adapter(cache, clock, transport).schedule("12345")
    with pytest.raises(RateLimited):
        adapter(cache, clock, transport).schedule("12346")
    assert transport.call_count == 1


@pytest.fixture
def provider(resources, monkeypatch):
    feed = Mock()
    first = option("12345", "BGM", "UBL", "09:00", "10:30")
    second = option("12346", "UBL", "SBC", "11:00", "15:30")
    later = option("12347", "UBL", "SBC", "12:00", "16:30")
    feed.between.side_effect = lambda a,b,d: {"trains": [first] if a == "BGM" else [second,later]}
    feed.schedule.side_effect = lambda train: (schedule(train, "BGM", "UBL", "09:00", "10:30")
                                              if train == "12345" else schedule(train, "UBL", "SBC", "11:00", "15:30"))
    feed.live.side_effect = lambda train, day, interval: report(train)
    monkeypatch.setattr(app, "rail_feed", lambda:feed)
    monkeypatch.setattr(app, "now", lambda:T)
    monkeypatch.setenv("FEED_MODE", "hybrid")
    return feed


def request(mode="live"):
    return {"mode":mode, "originId":"BGM", "interchangeId":"UBL", "destinationId":"SBC",
            "leg1":{"train":"12345","journeyDate":DAY,"boardingDate":DAY, "scheduledArrivalEpoch":1},
            "leg2":{"train":"12346","journeyDate":DAY,"boardingDate":DAY, "scheduledDepartureEpoch":2}}


def test_live_trip_real_schedule_then_risk_and_later_services(provider):
    trip = app.create(request(), owner="principal:test-rider")
    new = app.view(trip, T)
    assert new["source"] == "live" and new["pMiss"] is None
    assert new["leg1"]["delayMin"] is None and new["leg1"]["positionKm"] is None
    assert trip["leg1"]["scheduledArrivalEpoch"] == scheduled_epoch(DAY, "10:30", 1)
    assert provider.live.call_count == 0
    assert app.poller({}, None) == {"processed": 1}
    view = app.view(app.trip_by_id(trip["tripId"]), T)
    assert view["riskAvailable"] and view["pMiss"] is not None
    assert view["leg1"]["positionIsLive"] and view["leg1"]["delayMin"] == 9
    assert view["leg2"]["depEpoch"] == scheduled_epoch(DAY, "11:03", 1)
    assert view["nextServices"][0]["train"] == "12347"
    assert provider.live.call_count == 2
    change = event({"tripId": trip["tripId"], "addMinutes": 30}, "delay")
    assert app.simulator_handler(as_user(change, "other"), None)["statusCode"] == 403
    read = read_event(trip["tripId"])
    assert app.state_handler(as_user(read, "other"), None)["statusCode"] == 403
    assert app.state_handler(read, None)["statusCode"] == 200
    result = app.simulator_handler(change, None)
    assert result["statusCode"] == 400


def test_hybrid_overlay_is_explicit_and_no_email(provider):
    trip = app.create(request("hybrid"), owner="principal:test-rider")
    trip["simDelayMin"] = 14
    result = app.refresh_feed(trip, T)
    assert result["reportedDelayMin"] == 23 and result["overlayDelayMin"] == 14
    with pytest.raises(ValueError, match="do not send email"):
        app.create({**request("hybrid"), "email":"test@example.org"}, owner="principal:test-rider")
    rejected = app.simulator_handler(event({"tripId": trip["tripId"], "addMinutes": 10, "leg": "L2"}, "delay"), None)
    assert rejected["statusCode"] == 400


def test_live_mode_fails_closed_without_opt_in(provider, monkeypatch):
    monkeypatch.setenv("FEED_MODE","simulated")
    with pytest.raises(ValueError, match="disabled"):
        app.create(request(), owner="principal:test-rider")
    assert provider.between.call_count == 0


@pytest.mark.parametrize("status", ["NOT_STARTED", "not-yet-started", "Not Started", "scheduled"])
def test_onward_schedule_has_no_fabricated_observation(status):
    raw = {"trainNumber": "12345", "startDate": DAY, "status": status}
    assert onward_delay(raw, journey(), T) == (0, None)
    with pytest.raises(FeedUnavailable):
        onward_delay({**raw, "startDate": "2027-01-19"}, journey(), T)


@pytest.mark.parametrize("mode", ["live", "hybrid"])
def test_late_inbound_still_warns_before_onward_start(provider, mode, monkeypatch):
    monkeypatch.setenv("ENABLE_EMAIL_ALERTS", "true")
    client = boto3.client
    publish = Mock()
    monkeypatch.setattr(app.boto3, "client", lambda name, *a, **kw:
                        Mock(publish=publish) if name == "sns" else client(name, *a, **kw))
    inbound = report("12345", delay=40)
    second = {"trainNumber": "12346", "startDate": DAY, "status": "NOT_STARTED"}
    provider.live.side_effect = [inbound, second, inbound, report("12346")]
    trip = app.create(request(mode), owner="principal:test-rider")
    assert app.poller({}, None)["processed"] == 1
    stored = app.trip_by_id(trip["tripId"])
    result = app.view(stored, T)
    assert result["riskAvailable"] and result["state"] == "RED"
    assert result["pMiss"] > .95 and result["dataAgeMin"] == .5
    assert result["leg2"]["depEpoch"] == scheduled_epoch(DAY, "11:00", 1)
    assert result["leg2"]["delayMin"] == 0 and result["leg2"]["departureAssumed"]
    assert result["leg2"]["assumptionReason"] == "not_started"
    assert not result["leg2"]["departureIsEstimate"]
    assert app.cache_for(stored)["onwardReportEpoch"] is None
    assert result["nextServices"][0]["platform"] == "unknown"
    if mode == "live":
        publish.assert_called_once()
        assert "assumed on schedule" in publish.call_args.kwargs["Message"]
    else:
        publish.assert_not_called()
    app.refresh_feed(stored, T + 120)
    actual = app.evaluate(trip["tripId"], T + 120)
    assert actual["leg2"]["delayMin"] == 3 and actual["leg2"]["departureIsEstimate"]
    assert not actual["leg2"]["departureAssumed"] and actual["leg2"]["assumptionReason"] is None
    assert actual["leg2"]["depEpoch"] == scheduled_epoch(DAY, "11:03", 1)


@pytest.mark.parametrize("status,stop_status,reason", [
    ("CANCELLED", "", "cancelled"), ("DIVERTED", "", "diverted"),
    ("NOT_STARTED", "CANCELED", "cancelled"), ("SCHEDULED", "skipped", "diverted"),
    ("RUNNING", "diverted", "diverted"),
])
def test_unusable_onward_service_blocks_risk_even_when_inbound_late(provider, status, stop_status, reason):
    second = report("12346", status=status)
    second["route"][0]["status"] = stop_status
    provider.live.side_effect = [report("12345", delay=40), second]
    trip = app.create(request(), owner="principal:test-rider")
    app.refresh_feed(trip, T)
    result = app.evaluate(trip["tripId"], T)
    assert result["feedStatus"] == "onward_" + reason
    assert result["reportAvailable"] and not result["riskAvailable"]
    assert not result["leg2"]["departureAssumed"]
    assert result["pMiss"] is None and result["nextServices"] == []
    assert app.trip_by_id(trip["tripId"])["lastAlertState"] == "CLEAR"


def test_unavailable_onward_report_uses_timetable_but_missing_inbound_never_does(provider):
    provider.live.side_effect = [report("12345"), FeedUnavailable(), FeedUnavailable()]
    trip = app.create(request(), owner="principal:test-rider")
    app.refresh_feed(trip, T + 300)
    view = app.evaluate(trip["tripId"], T + 300)
    assert view["dataStale"] and view["dataAgeMin"] == 5.5
    assert view["riskAvailable"] and view["leg2"]["assumptionReason"] == "no_report"
    app.refresh_feed(trip, T + 420)
    unavailable = app.evaluate(trip["tripId"], T + 420)
    assert unavailable["pMiss"] is None and not unavailable["riskAvailable"]
    assert unavailable["leg1"]["delayMin"] is None and not unavailable["leg2"]["departureAssumed"]


def test_quota_config_is_stable_and_overridable(cache, monkeypatch):
    from railradar import configured_feed
    for key in ("BILLING_PERIOD", "MONTHLY_LIMIT", "DAILY_LIMIT", "MINUTE_LIMIT"):
        monkeypatch.delenv("RAILRADAR_" + key, raising=False)
    default = configured_feed(cache).quota
    assert (default.period, default.monthly, default.daily, default.minute) == ("2026-12", 500, 500, 30)
    monkeypatch.setenv("RAILRADAR_BILLING_PERIOD", "test-cycle")
    monkeypatch.setenv("RAILRADAR_MONTHLY_LIMIT", "320")
    assert configured_feed(cache).quota.daily == 320
    monkeypatch.setenv("RAILRADAR_DAILY_LIMIT", "70")
    monkeypatch.setenv("RAILRADAR_MINUTE_LIMIT", "12")
    configured = configured_feed(cache).quota
    assert (configured.period, configured.monthly, configured.daily, configured.minute) == ("test-cycle", 320, 70, 12)
    monkeypatch.setenv("RAILRADAR_BILLING_PERIOD", "unconfigured")
    with pytest.raises(ValueError, match="billing period"):
        configured_feed(cache)


def test_next_day_uses_boarding_date_and_verified_platforms(provider):
    original_search, original_schedule = provider.between.side_effect, provider.schedule.side_effect

    def search(a, b, day):
        if day == DAY:
            return original_search(a, b, day)
        assert (a, b, day) == ("UBL", "SBC", "2027-01-21")
        overnight = option("12348", a, b, "00:20", "06:00", day=2)
        return {"trains": [overnight, overnight, option("12349", a, b, "04:00", "09:00")]}

    def timetable(train):
        if train == "12348":
            result = schedule(train, "UBL", "SBC", "00:20", "06:00", day=2)
            result["route"][0]["platform"] = "6"
            return result
        if train == "12347":
            return schedule(train, "UBL", "SBC", "12:00", "16:30")
        return original_schedule(train)

    provider.between.side_effect = search
    provider.schedule.side_effect = timetable
    trip = app.create(request(), owner="principal:test-rider")
    app.refresh_feed(trip, T)
    view = app.evaluate(trip["tripId"], T)
    assert view["alternativesThrough"] == "2027-01-21"
    assert view["nextServices"] == [
        {"train": "12347", "depEpoch": scheduled_epoch(DAY, "12:00", 1), "platform": "2"},
        {"train": "12348", "depEpoch": scheduled_epoch(DAY, "00:20", 2), "platform": "6"},
    ]
    assert [item["train"] for item in trip["scheduledAlternatives"]] == ["12347", "12348", "12349"]
    assert provider.between.call_count == 3 and provider.schedule.call_count == 4


def test_optional_lookups_cannot_prevent_trip_or_risk(provider):
    original_search, original_schedule = provider.between.side_effect, provider.schedule.side_effect

    def search(a, b, day):
        if day != DAY:
            raise RateLimited()
        return original_search(a, b, day)

    def timetable(train):
        if train == "12347":
            raise FeedUnavailable()
        return original_schedule(train)

    provider.between.side_effect = search
    provider.schedule.side_effect = timetable
    trip = app.create(request("hybrid"), owner="principal:test-rider")
    app.refresh_feed(trip, T)
    view = app.evaluate(trip["tripId"], T)
    assert view["riskAvailable"] and view["alternativesThrough"] == DAY
    assert view["nextServices"] == [
        {"train": "12347", "depEpoch": scheduled_epoch(DAY, "12:00", 1), "platform": "unknown"}]


@pytest.mark.parametrize("exception,expected", [
    ({"type": "CANCELLED"}, "cancelled"),
    ({"type": "MULTIPLE", "multipleExceptions": [{"type": "RESCHEDULED"}, {"type": "DIVERTED"}]}, "diverted"),
])
def test_run_exceptions_override_unstarted_status(exception, expected):
    raw = {**report("12345", status="not-started"), "exceptions": [exception]}
    with pytest.raises(OnwardDisruption, match=expected):
        onward_delay(raw, journey(), T)
    raw["exceptions"] = [{"type": "RESCHEDULED"}]
    assert onward_delay(raw, journey(), T) == (0, None)
    raw["route"][-1]["status"] = "skipped"
    with pytest.raises(OnwardDisruption, match="diverted"):
        onward_delay(raw, journey(), T)
