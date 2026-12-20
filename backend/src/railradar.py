"""RailRadar transport, shared DynamoDB cache and schedule/live mappers.

No network call is made on import. Every outbound request, including retries,
must reserve a durable quota slot. Only schema-based fixtures are committed.
"""
from datetime import date, datetime, timedelta, timezone
import json
import math
import os
import re
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

import boto3
from botocore.exceptions import ClientError

BASE_URL = "https://api.railradar.in/v1"
IST = timezone(timedelta(hours=5, minutes=30))
MAX_PAYLOAD = 300_000


class FeedUnavailable(Exception):
    """No trustworthy report is available. A schedule is never an observation."""


class OnwardDisruption(FeedUnavailable):
    """The selected onward journey cannot serve the planned connection."""


class RateLimited(FeedUnavailable):
    pass


class ProviderError(FeedUnavailable):
    def __init__(self, status, remaining=None, delay=60):
        self.status, self.remaining, self.delay = status, remaining, delay
        super().__init__(f"RailRadar unavailable ({status})")


def train_number(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{5}", value):
        raise ValueError("Expected a five-digit train number")
    return value


def station_code(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z0-9]{2,8}", value):
        raise ValueError("Invalid station code")
    return value


def journey_date(value):
    return date.fromisoformat(value).isoformat()


def scheduled_epoch(source_date, clock, day):
    if not isinstance(clock, str) or not re.fullmatch(r"\d{2}:\d{2}", clock):
        raise ValueError("Scheduled time missing")
    if not 1 <= int(day) <= 15:
        raise ValueError("Invalid schedule day")
    d = date.fromisoformat(source_date) + timedelta(days=int(day) - 1)
    return int(datetime.fromisoformat(f"{d}T{clock}:00").replace(tzinfo=IST).timestamp())


def report_epoch(value):
    if not isinstance(value, str):
        raise FeedUnavailable("Report time missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise FeedUnavailable("Invalid report time") from exc
    if parsed.tzinfo is None:
        raise FeedUnavailable("Missing report timezone")
    return int(parsed.timestamp())


def number(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        return None
    return value


def schedule_leg(payload, train, source_date, origin, destination):
    """Resolve a chosen train against the provider's server-side timetable."""
    train_number(train)
    journey_date(source_date)
    if str(payload.get("train", {}).get("number")) != train:
        raise ValueError("Schedule train mismatch")
    route = payload.get("route", [])
    pairs = [(a, b) for a in route for b in route
             if a.get("station", {}).get("code") == origin
             and b.get("station", {}).get("code") == destination
             and a.get("isHalt") and b.get("isHalt")
             and a.get("sequence", 0) < b.get("sequence", 0)]
    if len(pairs) != 1:
        raise ValueError("Train does not have an unambiguous passenger route")
    a, b = pairs[0]
    depart = scheduled_epoch(source_date, a.get("departure"), a.get("departureDay", 0))
    arrive = scheduled_epoch(source_date, b.get("arrival"), b.get("arrivalDay", 0))
    if depart >= arrive:
        raise ValueError("Invalid schedule order")
    start, end = number(a.get("distance")), number(b.get("distance"))
    if start is None or end is None or end <= start:
        raise ValueError("Schedule distance missing")
    return {"train": train, "journeyDate": source_date,
            "scheduledDepartureEpoch": depart, "scheduledArrivalEpoch": arrive,
            "platform": str(a.get("platform") or "unknown"),
            "arrivalPlatform": str(b.get("platform") or "unknown"),
            "originDistanceKm": start, "destinationDistanceKm": end,
            "originSequence": a["sequence"], "destinationSequence": b["sequence"]}


def between_options(payload, boarding_date):
    """Search date is the boarding-station date, not always source date."""
    result = []
    if not isinstance(payload, dict) or not isinstance(payload.get("trains"), list):
        raise FeedUnavailable("Train search unavailable")
    for item in payload["trains"]:
        try:
            train = train_number(str(item["train"]["number"]))
            a, b = item["from"], item["to"]
            source = (date.fromisoformat(boarding_date) - timedelta(days=int(a["day"]) - 1)).isoformat()
            depart = scheduled_epoch(source, a["departure"], a["day"])
            arrive = scheduled_epoch(source, b["arrival"], b["day"])
            if arrive <= depart:
                continue
            result.append({"train": train, "name": str(item["train"].get("name", train)),
                           "journeyDate": source, "scheduledDepartureEpoch": depart,
                           "scheduledArrivalEpoch": arrive})
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return sorted(result, key=lambda item: item["scheduledDepartureEpoch"])


def report_status(item):
    return re.sub(r"[\s_-]+", "", str(item.get("status") or "").lower())


def disruption(payload, stops):
    """An explicit disruption takes priority over a scheduled train status."""
    statuses = {report_status(payload), *(report_status(stop) for stop in stops)}
    exceptions = payload.get("exceptions")
    for entry in exceptions if isinstance(exceptions, list) else []:
        if not isinstance(entry, dict):
            continue
        statuses.add(str(entry.get("type")).lower())
        nested = entry.get("multipleExceptions")
        if isinstance(nested, list):
            statuses.update(str(e.get("type")).lower() for e in nested if isinstance(e, dict))
    if statuses & {"cancelled", "canceled"}:
        return "cancelled"
    if statuses & {"diverted", "skipped"}:
        return "diverted"
    return None


UNSTARTED = {"notstarted", "notyetstarted", "scheduled"}


def map_live(payload, leg, t):
    """Map a single train's documented live fields, preserving the report age."""
    if str(payload.get("trainNumber")) != leg["train"] or payload.get("startDate") != leg["journeyDate"]:
        raise FeedUnavailable("Report belongs to another train journey")
    if report_status(payload) in UNSTARTED:
        raise FeedUnavailable("Inbound train has not started")
    route = payload.get("route") or []
    stop = next((s for s in route if s.get("sequence") == leg["destinationSequence"]), None)
    if stop is None:
        raise FeedUnavailable("Interchange stop missing")
    if disruption(payload, [stop]):
        raise FeedUnavailable("Interchange stop unavailable")
    last = report_epoch(payload.get("lastUpdatedAt"))
    if last > t + 60:
        raise FeedUnavailable("Report timestamp is in the future")
    delay = number(stop.get("delayArrival"))
    if delay is None:
        delay = number(payload.get("delayMinutes"))
    if delay is None:
        raise FeedUnavailable("Delay unavailable")
    current = payload.get("currentLocation") or {}
    distance = number(current.get("distanceFromOriginKm"))
    length = float(leg["destinationDistanceKm"]) - float(leg["originDistanceKm"])
    position = None if distance is None else max(0, min(length, distance - float(leg["originDistanceKm"])))
    sequence = number(current.get("sequence"))
    # When progress is unknown, count all remaining halts conservatively.
    stops = sum(s.get("isHalt") is True and leg["originSequence"] < s.get("sequence", 0)
                <= leg["destinationSequence"] and (sequence is None or s["sequence"] > sequence)
                for s in route)
    return {"source": "live", "reportedDelayMin": round(delay),
            "etaEpoch": int(leg["scheduledArrivalEpoch"]) + round(delay) * 60,
            "lastReportEpoch": last, "positionKm": position,
            "positionIsLive": position is not None and current.get("isActualPosition") is True
                              and payload.get("isLive") is True,
            "stopsRemaining": stops}


def onward_delay(payload, leg, t):
    """Return (minutes, observed_at). None as the timestamp means schedule only."""
    if (not isinstance(payload, dict) or str(payload.get("trainNumber")) != leg["train"]
            or payload.get("startDate") != leg["journeyDate"]):
        raise FeedUnavailable("Onward journey mismatch")
    route = payload.get("route")
    stops = [s for s in route if isinstance(s, dict)] if isinstance(route, list) else []
    boarding = next((s for s in stops if s.get("sequence") == leg["originSequence"]), None)
    relevant = (leg["originSequence"], leg["destinationSequence"])
    reason = disruption(payload, (s for s in stops if s.get("sequence") in relevant))
    if reason:
        raise OnwardDisruption(reason)
    if report_status(payload) in UNSTARTED:
        return 0, None
    if boarding is None:
        raise FeedUnavailable("Onward stop unavailable")
    last = report_epoch(payload.get("lastUpdatedAt"))
    if last > t + 60:
        raise FeedUnavailable("Onward timestamp is in the future")
    delay = number(boarding.get("delayDeparture"))
    if delay is None:
        delay = number(payload.get("delayMinutes"))
    if delay is None:
        if report_status(boarding) in UNSTARTED:
            return 0, None
        raise FeedUnavailable("Onward delay unavailable")
    return round(delay), last


def poll_interval(scheduled_arrival, t):
    remaining = scheduled_arrival - t
    return 0 if remaining > 90 * 60 else 120 if remaining <= 30 * 60 else 300


def conditional_failure(exc):
    return exc.response["Error"]["Code"] == "ConditionalCheckFailedException"


class Quota:
    """Atomic capped counters; reset billing ID only after the provider resets.

    Sequential conditional increments can conservatively overcount a rejected
    attempt, but cannot undercount or exceed any configured outbound cap.
    """
    def __init__(self, table, period, monthly=500, daily=500, minute=30):
        if not period or period == "unconfigured" or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", period):
            raise ValueError("Set a stable RailRadar billing period ID")
        if not 1 <= monthly <= 500 or not 1 <= minute <= 30 or not 1 <= daily <= 500:
            raise ValueError("RailRadar limits exceed the free plan")
        self.table, self.period = table, period
        self.monthly, self.daily, self.minute = monthly, min(daily, monthly), minute

    def reserve(self, t):
        for key, cap, ttl in [
            (f"minute#{t // 60}", self.minute, t + 120),
            (f"day#{t // 86400}", self.daily, t + 172800),
            (f"period#{self.period}", self.monthly, None),
        ]:
            try:
                args = {"Key": {"trainKey": "railradar#quota#" + key},
                        "UpdateExpression": "ADD #n :one",
                        "ConditionExpression": "attribute_not_exists(#n) OR #n < :limit",
                        "ExpressionAttributeNames": {"#n": "count"},
                        "ExpressionAttributeValues": {":one": 1, ":limit": cap}}
                if ttl:
                    args["UpdateExpression"] = "SET expiresAt = :ttl ADD #n :one"
                    args["ExpressionAttributeValues"][":ttl"] = ttl
                self.table.update_item(**args)
            except ClientError as exc:
                if conditional_failure(exc):
                    raise RateLimited("RailRadar request budget exhausted") from exc
                raise


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def http_get(path, params, key):
    request = Request(BASE_URL + path + ("?" + urlencode(params) if params else ""),
                      headers={"Authorization": "Bearer " + key, "Accept": "application/json"})
    try:
        with build_opener(NoRedirect).open(request, timeout=3) as response:
            raw = response.read(MAX_PAYLOAD + 1)
            remaining = response.headers.get("X-RateLimit-Remaining-Month")
    except HTTPError as exc:
        remaining = exc.headers.get("X-RateLimit-Remaining-Month")
        wait = exc.headers.get("Retry-After", "")
        raise ProviderError(exc.code, int(remaining) if str(remaining).isdigit() else None,
                            max(60, int(wait)) if str(wait).isdigit() else 60) from None
    except (URLError, TimeoutError, OSError):
        raise ProviderError(503) from None
    if len(raw) > MAX_PAYLOAD:
        raise ProviderError(502)
    try:
        envelope = json.loads(raw)
        if envelope.get("success") is not True or not isinstance(envelope.get("data"), dict):
            raise ValueError()
    except (ValueError, AttributeError):
        raise ProviderError(502) from None
    return envelope["data"], int(remaining) if str(remaining).isdigit() else None


class RailRadarFeed:
    def __init__(self, table, quota, parameter_name, transport=http_get, clock=time.time, secret=None):
        self.table, self.quota, self.parameter_name = table, quota, parameter_name
        self.transport, self.clock = transport, clock
        self.secret = secret or self._ssm_secret
        self._key = None

    def _ssm_secret(self):
        if not self.parameter_name:
            raise FeedUnavailable("RailRadar SecureString parameter not configured")
        try:
            parameter = boto3.client("ssm").get_parameter(Name=self.parameter_name, WithDecryption=True)["Parameter"]
        except ClientError:
            raise FeedUnavailable("RailRadar secret unavailable") from None
        if parameter.get("Type") != "SecureString" or not parameter.get("Value"):
            raise FeedUnavailable("RailRadar key must be an SSM SecureString")
        return parameter["Value"]

    def _get(self, key):
        return self.table.get_item(Key={"trainKey": key}, ConsistentRead=True).get("Item", {})

    def _circuit_key(self):
        return "railradar#circuit#" + self.quota.period

    def _request(self, path, params):
        circuit = self._get(self._circuit_key())
        t = int(self.clock())
        if circuit.get("exhausted") or int(circuit.get("blockedUntil", 0)) > t:
            raise RateLimited("RailRadar circuit open")
        if self._key is None:
            self._key = self.secret()
        for attempt in range(2):
            self.quota.reserve(int(self.clock()))
            try:
                data, remaining = self.transport(path, params, self._key)
            except ProviderError as exc:
                circuit = self.table.update_item(
                    Key={"trainKey": self._circuit_key()},
                    UpdateExpression="ADD failures :one",
                    ExpressionAttributeValues={":one": 1}, ReturnValues="ALL_NEW")["Attributes"]
                if exc.remaining == 0:
                    self.table.update_item(Key={"trainKey": self._circuit_key()},
                                           UpdateExpression="SET exhausted = :yes",
                                           ExpressionAttributeValues={":yes": True})
                    raise
                if exc.status == 429 or exc.status in (401, 403) or int(circuit["failures"]) >= 3:
                    self.table.update_item(Key={"trainKey": self._circuit_key()},
                                           UpdateExpression="SET blockedUntil = :until",
                                           ExpressionAttributeValues={":until": t + max(exc.delay, 300)})
                    raise
                if attempt or exc.status < 500:
                    raise
            else:
                # Keep an exhausted flag intact even if another request succeeds.
                self.table.update_item(Key={"trainKey": self._circuit_key()},
                                       UpdateExpression="SET failures = :zero",
                                       ExpressionAttributeValues={":zero": 0})
                if remaining == 0:
                    self.table.update_item(Key={"trainKey": self._circuit_key()},
                                           UpdateExpression="SET exhausted = :yes",
                                           ExpressionAttributeValues={":yes": True})
                return data
        raise FeedUnavailable("RailRadar request failed")

    def _cached(self, key, path, params, interval):
        t = int(self.clock())
        key = "railradar#" + key
        stale = self._get(key)
        if "payload" in stale and t < min(int(stale.get("refreshAt", 0)), int(stale.get("fetchedAt", t)) + interval):
            return json.loads(stale["payload"])
        # Keep lease separate: a failed refresh must never delete the last data.
        lease = key + "#lease"
        owner = uuid.uuid4().hex
        try:
            self.table.put_item(Item={"trainKey": lease, "owner": owner, "expiresAt": t + 20},
                                ConditionExpression="attribute_not_exists(trainKey) OR expiresAt <= :t",
                                ExpressionAttributeValues={":t": t})
        except ClientError as exc:
            if not conditional_failure(exc):
                raise
            if "payload" in stale:
                return json.loads(stale["payload"])
            raise FeedUnavailable("Report refresh in progress") from None
        try:
            stale = self._get(key)
            if "payload" in stale and t < min(int(stale.get("refreshAt", 0)), int(stale.get("fetchedAt", t)) + interval):
                return json.loads(stale["payload"])
            if int(stale.get("retryAt", 0)) > t:
                if "payload" in stale:
                    return json.loads(stale["payload"])
                raise FeedUnavailable("Report refresh deferred")
            try:
                data = self._request(path, params)
                raw = json.dumps(data, separators=(",", ":"), allow_nan=False)
                if len(raw.encode()) > MAX_PAYLOAD:
                    raise FeedUnavailable("Report exceeds cache limit")
            except FeedUnavailable:
                self.table.update_item(Key={"trainKey": key},
                                       UpdateExpression="SET retryAt = :retry, expiresAt = :expiry",
                                       ExpressionAttributeValues={":retry": t + 120, ":expiry": t + 172800})
                if "payload" in stale:
                    return json.loads(stale["payload"])
                raise
            self.table.put_item(Item={"trainKey": key, "payload": raw,
                                      "refreshAt": t + interval, "fetchedAt": t, "expiresAt": t + 172800})
            return data
        finally:
            try:
                self.table.delete_item(Key={"trainKey": lease}, ConditionExpression="#o = :owner",
                                       ExpressionAttributeNames={"#o": "owner"},
                                       ExpressionAttributeValues={":owner": owner})
            except ClientError as exc:
                if not conditional_failure(exc):
                    raise

    def schedule(self, train):
        train = train_number(train)
        return self._cached(f"schedule#{train}", f"/trains/{train}", {}, 86400)

    def between(self, origin, destination, boarding_date):
        origin, destination, boarding_date = station_code(origin), station_code(destination), journey_date(boarding_date)
        return self._cached(f"between#{origin}#{destination}#{boarding_date}",
                            f"/trains/between/{origin}/{destination}", {"date": boarding_date}, 21600)

    def live(self, train, source_date, interval):
        train, source_date = train_number(train), journey_date(source_date)
        if interval not in (120, 300):
            raise FeedUnavailable("Train is outside the polling window")
        return self._cached(f"live#{train}#{source_date}", f"/trains/{train}/live", {"date": source_date}, interval)


def configured_feed(table):
    quota = Quota(table, os.environ.get("RAILRADAR_BILLING_PERIOD", "2026-12"),
                  monthly=int(os.getenv("RAILRADAR_MONTHLY_LIMIT", "500")),
                  daily=int(os.getenv("RAILRADAR_DAILY_LIMIT", "500")),
                  minute=int(os.getenv("RAILRADAR_MINUTE_LIMIT", "30")))
    return RailRadarFeed(table, quota, os.environ.get("RAILRADAR_KEY_PARAMETER", ""))
