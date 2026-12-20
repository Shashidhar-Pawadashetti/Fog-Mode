"""Schema-based RailRadar fixtures; no real key, requests, or recorded data."""
import copy
from datetime import datetime
from unittest.mock import Mock
import boto3
import pytest
from moto import mock_aws
import app
from railradar import (FeedUnavailable, ProviderError, Quota, RailRadarFeed,
                       RateLimited, between_options, map_live, onward_delay,
                       poll_interval, schedule_leg, scheduled_epoch)
from test_backend import resources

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


@pytest.mark.parametrize("status", ["CANCELLED", "NOT_STARTED"])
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
    trip = app.create(request())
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
    result = app.simulator_handler({"tripId":trip["tripId"], "pathParameters":{"action":"delay"}, "addMinutes":30}, None)
    assert result["statusCode"] == 400


def test_hybrid_overlay_is_explicit_and_no_email(provider):
    trip = app.create(request("hybrid"))
    trip["simDelayMin"] = 14
    result = app.refresh_feed(trip, T)
    assert result["reportedDelayMin"] == 23 and result["overlayDelayMin"] == 14
    with pytest.raises(ValueError, match="do not send email"):
        app.create({**request("hybrid"), "email":"test@example.org"})


def test_live_mode_fails_closed_without_opt_in(provider, monkeypatch):
    monkeypatch.setenv("FEED_MODE","simulated")
    with pytest.raises(ValueError, match="disabled"):
        app.create(request())
    assert provider.between.call_count == 0
