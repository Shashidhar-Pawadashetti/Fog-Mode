"""Lambda handlers. Internal storage uses Decimal; external JSON uses numbers."""
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import time
import uuid
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from boto3.dynamodb.conditions import Key
import boto3
from botocore.exceptions import BotoCoreError, ClientError
from risk import assess, transition, walking_p80, PROFILES, ORDER
from seed_data import INBOUND_STOPS_KM, STATIONS, SERVICES
from railradar import FeedUnavailable, IST
import live_trips
from simulated_feed import SimulatedFeed

LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)
STALE_AFTER_SECONDS = 300
# Keep the existing DueTrips key schema. Only the stored mode is suffixed.
POLL_SHARDS = 8
DEMO_ROUTE = {"originId": "BGM", "interchangeId": "UBL", "destinationId": "SBC"}


def poll_key(trip_id, mode="simulated"):
    return f"{mode}#{int(trip_id[:8], 16) % POLL_SHARDS}"



@lru_cache(maxsize=1)
def directory():
    return json.loads(Path(__file__).with_name("stations.json").read_bytes())


def route_for(data):
    # Older snapshots only stored interchangeId.
    return {key: data.get(key, default) for key, default in DEMO_ROUTE.items()}


def simulated_interchange(route):
    # Only the demo has surveyed track geometry. Use the great-circle
    # distance for simulated progress elsewhere and one inbound call.
    _, lon1, lat1 = directory()[route["originId"]]
    name, lon2, lat2 = directory()[route["interchangeId"]]
    a = (math.sin(math.radians(lat2 - lat1) / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
         * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    distance = 12742 * math.asin(math.sqrt(a))
    return {"name": name, "distanceKm": round(distance, 3), "walkMean": 6,
            "walkSpread": 2, "platformChangeProb": .15}


def now():
    return int(time.time())


def to_db(value):
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {key: to_db(item) for key, item in value.items()}
    if isinstance(value, list):
        return [to_db(item) for item in value]
    return value


def encode(value):
    return json.dumps(value, default=lambda v: float(v) if isinstance(v, Decimal) else str(v))


def table(name):
    return boto3.resource("dynamodb").Table(os.environ[name])


def load(name, key):
    return table(name).get_item(Key=key, ConsistentRead=True).get("Item")


def save(name, item):
    table(name).put_item(Item=to_db(item))


def response(status, body):
    headers = {"Content-Type": "application/json", "Cache-Control": "no-store",
               "X-Content-Type-Options": "nosniff"}
    return {"statusCode": status, "headers": headers, "body": encode(body)}


class MissingRecord(LookupError):
    pass


class InvalidRequest(ValueError):
    pass


def body(event):
    if "body" not in event:
        if "requestContext" in event:
            raise InvalidRequest("Missing JSON body")
        return event
    raw = event["body"]
    if (event.get("isBase64Encoded") or not isinstance(raw, str)
            or len(raw.encode("utf-8")) > 16384):
        raise InvalidRequest("Expected a JSON body up to 16 KiB")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise InvalidRequest("Invalid JSON") from None
    if not isinstance(data, dict):
        raise InvalidRequest("Expected a JSON object")
    return data


def integer(value, field):
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,12}", value):
        return int(value)
    if type(value) is not int:
        raise InvalidRequest(f"{field} must be an integer")
    return value


def label(value, field, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise InvalidRequest(f"Invalid {field}")
    return value.strip()


class MissingIdentity(Exception):
    pass


def context_fields(parent, key):
    value = parent.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise MissingIdentity()
    return value


def request_owner(event):
    """Use gateway identity, never a subject supplied in the trip payload."""
    context = context_fields(event, "requestContext")
    identity = context_fields(context, "identity")
    caller = identity.get("userArn")
    role = os.getenv("TRUSTED_PROXY_ROLE_ARN")
    if not role:
        authorizer = context_fields(context, "authorizer")
        claims = context_fields(authorizer, "claims") or context_fields(context_fields(authorizer, "jwt"), "claims")
        # Subject identifiers are unique within their issuing authority.
        subject = claims.get("sub")
        if isinstance(subject, str) and subject.strip():
            return "sub:" + encode([claims.get("iss"), subject])
        # Separate principal types from each other and from existing proxy subjects.
        for source, value in (("principal", authorizer.get("principalId")),
                              ("iam", caller),
                              ("user", identity.get("user"))):
            if isinstance(value, str) and value.strip():
                return f"{source}:{value}"
        raise MissingIdentity()

    # The configured signer must authenticate the subject. Never use the
    # proxy's IAM session itself as a fallback for a missing end user.
    if not caller:
        raise MissingIdentity()
    if not isinstance(caller, str) or not re.fullmatch(re.escape(role) + r"/[\w+=,.@-]+", caller):
        raise PermissionError()
    headers = event.get("multiValueHeaders") or event.get("headers") or {}
    values = [value for key, value in headers.items() if key.lower() == "x-fog-subject"]
    if len(values) == 1 and isinstance(values[0], list):
        values = values[0]
    if not values or (len(values) == 1 and isinstance(values[0], str) and not values[0].strip()):
        raise MissingIdentity()
    if (len(values) != 1 or not isinstance(values[0], str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", values[0])):
        raise PermissionError()
    return values[0]


def route_api(fn):
    def wrapped(event, context=None):
        try:
            return response(200, fn(event, request_owner(event)))
        except MissingIdentity:
            return response(401, {"error": "Authentication required"})
        except PermissionError:
            return response(403, {"error": "Access denied"})
        except InvalidRequest as exc:
            return response(400, {"error": str(exc)})
        except FeedUnavailable:
            return response(503, {"error": "RailRadar temporarily unavailable; try later or choose the simulator"})
        except MissingRecord:
            return response(404, {"error": "Trip or station not found"})
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return response(409, {"error": "Concurrent update; retry"})
            LOG.error("AWS operation failed: %s", exc.response["Error"]["Code"])
            return response(503, {"error": "Backend temporarily unavailable"})
        except (BotoCoreError, RuntimeError):
            LOG.error("Backend unavailable for %s", fn.__name__)
            return response(503, {"error": "Backend temporarily unavailable"})
        except Exception as exc:
            LOG.error("Unexpected %s in %s", type(exc).__name__, fn.__name__)
            return response(500, {"error": "Internal error"})
    return wrapped


def trip_by_id(trip_id):
    trip = load("TRIPS_TABLE", {"tripId": trip_id})
    if not trip:
        raise MissingRecord()
    return trip


def accessible_trip(trip_id, owner):
    if not isinstance(trip_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", trip_id):
        raise InvalidRequest("Invalid tripId")
    trip = trip_by_id(trip_id)
    if int(trip["expiresAt"]) <= now():
        raise MissingRecord()
    # Never let a caller claim a legacy row simply by knowing its trip ID.
    if not trip.get("ownerId") or trip["ownerId"] != owner:
        raise PermissionError()
    return trip


def alerts_enabled():
    return os.getenv("ENABLE_EMAIL_ALERTS") == "true" and not os.getenv("TRUSTED_PROXY_ROLE_ARN")


def station_for(trip):
    route = route_for(trip)
    if route != DEMO_ROUTE:
        station = simulated_interchange(route)
    else:
        station = load("STATIONS_TABLE", {"stationId": trip["interchangeId"]})
        if not station:
            raise MissingRecord()
    if trip.get("mode", "simulated").partition("#")[0] != "simulated":
        station = {**station, "distanceKm": float(trip["leg1"]["destinationDistanceKm"]) - float(trip["leg1"]["originDistanceKm"])}
    return station


def rail_feed():
    return live_trips.provider(table("FEED_TABLE"))


def is_real(trip):
    return trip["mode"].partition("#")[0] in {"live", "hybrid", "replay"}


def live_cache(trip, t):
    if not live_trips.allowed_mode(trip["mode"].partition("#")[0]):
        report = {"source": "live", "reportAvailable": False, "riskAvailable": False, "feedStatus": "disabled"}
    else:
        report = live_trips.project(rail_feed(), trip, t)
    if trip["mode"].partition("#")[0] == "replay":
        report.update(source="simulated", positionIsLive=False)
    report.update(trainKey=trip["tripId"], expiresAt=int(trip["expiresAt"]))
    save("FEED_TABLE", report)
    return report


def cache_for(trip):
    return load("FEED_TABLE", {"trainKey": trip["tripId"]}) or {}


def replace_trip(trip):
    """Optimistic concurrency for poller and simulator writes."""
    if trip["completed"]:
        trip.pop("nextPollEpoch", None)  # Remove from the sparse due-time index.
    elif trip["mode"] == "simulated" and "nextPollEpoch" in trip:
        trip["mode"] = poll_key(trip["tripId"])
    previous = int(trip.get("version", 0))
    trip["version"] = previous + 1
    table("TRIPS_TABLE").put_item(Item=to_db(trip), ConditionExpression="#v = :v",
                                  ExpressionAttributeNames={"#v": "version"},
                                  ExpressionAttributeValues={":v": previous})


def email_digest(endpoint):
    return hashlib.sha256(endpoint.lower().encode("utf-8")).hexdigest()


def subscribe_email(email, trip, t):
    """Keep raw addresses in SNS only. Never initiate an unapproved confirmation."""
    if not alerts_enabled():
        raise InvalidRequest("Email alerts are disabled")
    if not isinstance(email, str) or len(email) > 254 or not email.isascii():
        raise InvalidRequest("Invalid alert email")
    local, _, domain = email.partition("@")
    if (not re.fullmatch(r"[a-zA-Z0-9_%+'!#$&*/=?^\x60{|}~.-]{1,64}", local)
            or local.startswith(".") or local.endswith(".") or ".." in local
            or not re.fullmatch(r"(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}", domain)):
        raise InvalidRequest("Invalid alert email")
    endpoint = f"{local}@{domain.lower()}"
    digest = email_digest(endpoint)
    status = link_subscription(digest, trip["tripId"], t)
    if status is None:
        approved = os.getenv("ALERT_EMAIL_HASHES", "").split(",")
        if digest not in approved:
            trip["emailStatus"] = "unavailable"
            return
        # A conditional claim also covers concurrent creates and SNS list lag.
        cache = table("FEED_TABLE")
        key = {"trainKey": "confirmation#" + digest}
        try:
            cache.put_item(Item={**key, "expiresAt": t + 300},
                           ConditionExpression="attribute_not_exists(trainKey) OR expiresAt <= :t",
                           ExpressionAttributeValues={":t": t})
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
        else:
            try:
                boto3.client("sns").subscribe(
                    TopicArn=os.environ["ALERT_TOPIC_ARN"], Protocol="email", Endpoint=endpoint,
                    Attributes={"FilterPolicy": encode({"tripId": [trip["tripId"]]})})
            except Exception:
                cache.delete_item(Key=key)
                raise
        status = "pending"
    trip["emailStatus"] = status
    if status == "pending":
        trip["pendingEmailDigest"] = digest


def link_subscription(digest, trip_id, t):
    """Link an existing endpoint, never send a confirmation from the scheduler."""
    sns = boto3.client("sns")
    topic = os.environ["ALERT_TOPIC_ARN"]
    for page in sns.get_paginator("list_subscriptions_by_topic").paginate(TopicArn=topic):
        for sub in page["Subscriptions"]:
            if sub["Protocol"] != "email" or email_digest(sub["Endpoint"]) != digest:
                continue
            arn = sub["SubscriptionArn"]
            if not arn.startswith("arn:"):
                return "pending"
            attrs = sns.get_subscription_attributes(SubscriptionArn=arn)["Attributes"]
            if attrs.get("PendingConfirmation") == "true":
                return "pending"
            ids = json.loads(attrs.get("FilterPolicy", "{}")).get("tripId", [])
            if trip_id in ids:
                return "subscribed"
            active = []
            for previous_id in ids:
                previous = load("TRIPS_TABLE", {"tripId": previous_id})
                if previous and int(previous["expiresAt"]) > t:
                    active.append(previous_id)
            sns.set_subscription_attributes(SubscriptionArn=arn, AttributeName="FilterPolicy",
                                            AttributeValue=encode({"tripId": active + [trip_id]}))
            return "subscribed"
    return None


def can_alert(trip):
    return (alerts_enabled() and trip.get("demoAlerts", "ownerId" not in trip)
            and trip["mode"].partition("#")[0] in {"simulated", "live"})


def reconcile_email(trip, t):
    if "pendingEmailDigest" not in trip or not can_alert(trip):
        return
    try:
        status = link_subscription(trip["pendingEmailDigest"], trip["tripId"], t)
    except ClientError as exc:
        LOG.warning("Email linking deferred: %s", exc.response["Error"]["Code"])
        return
    if status == "subscribed":
        trip["emailStatus"] = status
        del trip["pendingEmailDigest"]


def create(data, owner):
    if not isinstance(owner, str) or not owner.strip():
        raise MissingIdentity()
    profile = data.get("riderProfile", "normal")
    if not isinstance(profile, str) or profile not in PROFILES:
        raise InvalidRequest("riderProfile must be normal, luggage or step-free")
    mode = data.get("mode", "simulated")
    if not isinstance(mode, str) or mode not in {"simulated", "live", "hybrid", "replay"} or not live_trips.allowed_mode(mode):
        raise InvalidRequest("Requested feed mode is disabled")
    if mode in {"hybrid", "replay"} and data.get("email"):
        raise InvalidRequest("What-if trips do not send email alerts")
    leg1, leg2 = data.get("leg1"), data.get("leg2")
    if not isinstance(leg1, dict) or not isinstance(leg2, dict):
        raise InvalidRequest("Both leg1 and leg2 are required")
    t = now()
    route = route_for(data)
    for key, code in route.items():
        if not isinstance(code, str) or code not in directory():
            raise InvalidRequest(f"Unknown station code for {key}")
    if len(set(route.values())) != 3:
        raise InvalidRequest("Choose three different stations")
    if route == DEMO_ROUTE and not load("STATIONS_TABLE", {"stationId": route["interchangeId"]}):
        raise RuntimeError("Station seed data missing")
    later = []
    if mode != "simulated":
        try:
            leg1, leg2, later = live_trips.plan(rail_feed(), route, data)
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidRequest("Invalid train selection or schedule") from exc
    arrival = integer(leg1.get("scheduledArrivalEpoch"), "scheduledArrivalEpoch")
    departure = integer(leg2.get("scheduledDepartureEpoch"), "scheduledDepartureEpoch")
    if not t - 60 <= arrival <= t + 24 * 3600 or not arrival < departure <= arrival + 6 * 3600:
        raise InvalidRequest("Provide a future arrival within 24h and subsequent departure within 6h")
    trip_id = uuid.uuid4().hex
    trip = {"tripId": trip_id, "ownerId": owner, "version": 0, "mode": poll_key(trip_id, mode), "state": "CLEAR",
            "riderProfile": profile, **route, "routeId": route["interchangeId"] + "-" + route["destinationId"],
            "leg1": {"train": label(leg1.get("train"), "train", 20), "scheduledArrivalEpoch": arrival},
            "leg2": {"train": label(leg2.get("train"), "train", 20), "scheduledDepartureEpoch": departure,
                     "platform": label(leg2.get("platform", "3"), "platform", 10)},
            "createdAt": t, "expiresAt": departure + 7200, "nextPollEpoch": t,
            "simDelayMin": 0, "onwardDelayMin": 0, "frozen": False, "pMiss": 0,
            "lastAlertState": "CLEAR", "lastAlertEpoch": 0, "streak": 0, "pendingState": None,
            "nextServices": [], "completed": False}
    # Ownership is mandatory now, so record demo alert eligibility separately.
    if alerts_enabled() and mode in {"simulated", "live"}:
        trip["demoAlerts"] = True
    if mode != "simulated":
        trip.update(leg1=leg1, leg2=leg2, scheduledAlternatives=later)
        trip["nextPollEpoch"] = live_trips.next_poll(trip, t)
        # An initial poll is due now only if inside the live polling window.
        if arrival - t <= 90 * 60:
            trip["nextPollEpoch"] = t
    if "email" in data:
        subscribe_email(data["email"], trip, t)
    if mode == "simulated":
        refresh_feed(trip, t)
    save("TRIPS_TABLE", trip)
    return trip


def refresh_feed(trip, t):
    if is_real(trip):
        return live_cache(trip, t)
    existing = cache_for(trip)
    feed = SimulatedFeed().report(trip, t, station_for(trip), existing)
    if feed is not existing:
        save("FEED_TABLE", feed)
    return feed


def view(trip, t=None):
    t = now() if t is None else t
    station = station_for(trip)
    feed = cache_for(trip)
    last_report = int(feed.get("lastReportEpoch", trip["createdAt"]))
    if is_real(trip):
        return live_view(trip, station, feed, t)
    return {"tripId": trip["tripId"], "riderProfile": trip["riderProfile"], "state": trip["state"], "pMiss": float(trip["pMiss"]), "source": "simulated",
            "dataAgeMin": round(max(0, t - last_report) / 60, 2), "mode": trip["mode"].partition("#")[0],
            **({"emailStatus": trip["emailStatus"]} if "emailStatus" in trip else {}),
            "dataStale": t - last_report >= STALE_AFTER_SECONDS,
            "route": route_for(trip),
            "interchange": {"station": station["name"], "distanceKm": float(station["distanceKm"])},
            "leg1": {"train": trip["leg1"]["train"], "delayMin": int(feed.get("reportedDelayMin", 0)),
                     "etaEpoch": int(feed.get("etaEpoch", trip["leg1"]["scheduledArrivalEpoch"])),
                     "lastReportEpoch": last_report, "positionKm": float(feed.get("positionKm", 0)),
                     "positionIsLive": False},
            "leg2": {"train": trip["leg2"]["train"], "depEpoch": int(trip["leg2"]["scheduledDepartureEpoch"]) + int(trip["onwardDelayMin"]) * 60,
                     "platform": trip["leg2"]["platform"], "positionKm": float(station["distanceKm"])},
            "nextServices": trip.get("nextServices", [])}


def live_view(trip, station, feed, t):
    # Missing telemetry is null, not a fabricated zero-minute delay or GPS fix.
    reported = bool(feed.get("reportAvailable"))
    available = bool(feed.get("riskAvailable") and trip.get("riskEvaluated"))
    stamp = int(feed["lastReportEpoch"]) if reported else None
    onward_stamp = feed.get("onwardReportEpoch")
    oldest = min(stamp, int(onward_stamp)) if stamp is not None and onward_stamp is not None else stamp
    onward = feed.get("onwardDelayMin")
    assumption = feed.get("onwardAssumption")
    return {"tripId": trip["tripId"], "riderProfile": trip["riderProfile"], "state": trip["state"],
            "pMiss": float(trip["pMiss"]) if available else None,
            "source": "simulated" if trip["mode"].partition("#")[0] == "replay" else "live", "riskAvailable": available, "reportAvailable": reported,
            "feedStatus": feed.get("feedStatus", "waiting_for_poll_window"),
            "alternativesThrough": trip["leg2"].get("alternativesThrough"),
            "dataAgeMin": round(max(0, t - oldest) / 60, 2) if oldest is not None else None,
            "dataStale": oldest is None or t - oldest >= STALE_AFTER_SECONDS,
            "mode": trip["mode"].partition("#")[0], "route": route_for(trip),
            **({"emailStatus": trip["emailStatus"]} if "emailStatus" in trip else {}),
            "interchange": {"station": station["name"], "distanceKm": float(station["distanceKm"])},
            "leg1": {"train": trip["leg1"]["train"], "delayMin": feed.get("reportedDelayMin"),
                     "etaEpoch": feed.get("etaEpoch"), "lastReportEpoch": stamp,
                     "scheduledArrivalEpoch": int(trip["leg1"]["scheduledArrivalEpoch"]),
                     "positionKm": feed.get("positionKm"), "positionIsLive": bool(feed.get("positionIsLive")),
                     "overlayDelayMin": feed.get("overlayDelayMin", 0)},
            "leg2": {"train": trip["leg2"]["train"],
                     "depEpoch": int(trip["leg2"]["scheduledDepartureEpoch"]) + int(onward or 0) * 60,
                     "delayMin": onward, "departureAssumed": bool(assumption),
                     "departureIsEstimate": onward is not None and not assumption,
                     "assumptionReason": assumption, "platform": trip["leg2"]["platform"],
                     "positionKm": None}, "nextServices": trip.get("nextServices", []) if available else []}


def alternatives(trip, arrival, station):
    if is_real(trip):
        walk = walking_p80(float(station["walkMean"]), float(station["walkSpread"]), trip["riderProfile"])
        return [s for s in trip["scheduledAlternatives"] if int(s["depEpoch"]) >= arrival + math.ceil(walk * 60)][:2]
    if route_for(trip) != DEMO_ROUTE:
        return []
    walk = walking_p80(float(station["walkMean"]), float(station["walkSpread"]), trip["riderProfile"])
    cutoff = arrival + math.ceil(walk * 60)
    planned_departure = int(trip["leg2"]["scheduledDepartureEpoch"])
    items = table("TIMETABLE_TABLE").query(KeyConditionExpression=Key("routeId").eq(trip["routeId"]))["Items"]
    return [{"train": s["train"], "depEpoch": planned_departure + int(s["offsetMin"]) * 60,
             "platform": s["platform"]} for s in items
            if int(s["offsetMin"]) > 0 and planned_departure + int(s["offsetMin"]) * 60 >= cutoff][:2]


def release_alert(trip, alert, last_epoch, last_state, t):
    """Requeue a failed send without undoing a newer reservation or a reset."""
    for attempt in range(3):
        if trip.get("lastAlertId") != alert["eventId"]:
            return
        trip.update(lastAlertEpoch=last_epoch, lastAlertState=last_state)
        trip.pop("lastAlertId")
        if trip["state"] == alert["state"]:
            trip.setdefault("pendingAlert", alert)
            trip.update(completed=False, nextPollEpoch=t)
        try:
            replace_trip(trip)
            return
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException" or attempt == 2:
                raise
            trip = trip_by_id(trip["tripId"])


def evaluate(trip_id, t=None):
    t = now() if t is None else t
    trip = trip_by_id(trip_id)
    if int(trip["expiresAt"]) <= t:
        raise MissingRecord()
    if trip["completed"]:
        return view(trip, t)
    station, feed = station_for(trip), cache_for(trip)
    real = is_real(trip)
    if real and not feed.get("riskAvailable"):
        trip.update(riskEvaluated=False, nextServices=[], streak=0, pendingState=None)
        trip.pop("amberSinceEpoch", None)
        trip.pop("pendingAlert", None)
        replace_trip(trip)
        return view(trip, t)
    if not feed:
        raise RuntimeError("No feed report")
    stamp = int(feed["lastReportEpoch"])
    if real and feed.get("onwardReportEpoch") is not None:
        stamp = min(stamp, int(feed["onwardReportEpoch"]))
    age = max(0, (t - stamp) / 60)
    arrival = int(feed["etaEpoch"])
    if real:
        stops = int(feed["stopsRemaining"])
        trip.update(onwardDelayMin=int(feed["onwardDelayMin"]), riskEvaluated=True)
    else:
        inbound = INBOUND_STOPS_KM if route_for(trip) == DEMO_ROUTE else (station["distanceKm"],)
        stops = sum(km > float(feed["positionKm"]) for km in inbound)
    p = assess((int(trip["leg2"]["scheduledDepartureEpoch"]) - int(trip["leg1"]["scheduledArrivalEpoch"])) / 60,
               int(feed["reportedDelayMin"]), age, stops, float(station["walkMean"]),
               float(station["walkSpread"]), float(station["platformChangeProb"]),
               trip["riderProfile"], int(trip["onwardDelayMin"]))
    departure = int(trip["leg2"]["scheduledDepartureEpoch"]) + int(trip["onwardDelayMin"]) * 60
    state, pending, streak = trip["state"], trip.get("pendingState"), int(trip["streak"])
    # Anchor the bucket to the first Amber observation. Even a poll just across
    # a wall-clock minute boundary must wait 60s to confirm it. Red never waits.
    if t - int(trip.get("amberSinceEpoch", t)) < 60:
        streak = 0
    state, pending, streak = transition(state, p, (arrival - t) / 60, trip["riderProfile"],
                                        pending, streak, certain=(age <= 1 and arrival >= departure))
    if pending == "AMBER":
        trip.setdefault("amberSinceEpoch", t)
    else:
        trip.pop("amberSinceEpoch", None)
    services = alternatives(trip, max(arrival, t), station)
    old_services = trip.get("nextServices", [])
    last_state = trip.get("lastAlertState", "CLEAR")
    last_epoch = int(trip["lastAlertEpoch"])
    state_change = state != last_state
    changed_services = old_services != services and state != "CLEAR" and trip["state"] == state
    alert = trip.get("pendingAlert")
    enabled = can_alert(trip)
    if alert and (not enabled or alert["state"] != state):
        trip.pop("pendingAlert")
        alert = None
    # Retry the same event after a failed publish. A warning that never went
    # out cannot produce a recovery, and an explicit reset clears the history.
    if enabled and (state_change or changed_services) and not alert:
        alert = {"state": state, "eventId": uuid.uuid4().hex}
        trip["pendingAlert"] = alert
    cooldown = int(os.getenv("ALERT_COOLDOWN_SECONDS", "300"))
    # Only a higher severity than the last published alert bypasses cooldown.
    # A queued recovery stays pending until eligible, and is dropped if obsolete.
    escalation = ORDER[state] > ORDER[last_state]
    publish = bool(alert and (escalation or t - last_epoch >= cooldown))
    if publish:
        trip.update(lastAlertEpoch=t, lastAlertState=state, lastAlertId=alert["eventId"])
        trip.pop("pendingAlert", None)
    trip.update(state=state, pMiss=p, pendingState=pending, streak=streak, nextServices=services)
    actual_arrival = int(trip["leg1"]["scheduledArrivalEpoch"]) + int(trip["simDelayMin"]) * 60
    # Provider ETA is not proof of arrival. Let real trips expire rather than declaring completion from a prediction.
    trip["completed"] = not real and t >= actual_arrival and not trip["frozen"]
    replace_trip(trip)
    if publish:
        try:
            result = view(trip, t)
            recovery = ORDER[state] < ORDER[last_state]
            if recovery:
                text = (f"Connection risk recovered from {last_state} to CLEAR. " if state == "CLEAR"
                        else f"Connection risk decreased from {last_state} to AMBER. Remain prepared. ")
            else:
                text = "Connection risk changed. "
            if result["leg2"].get("departureAssumed"):
                text += "The onward train is assumed on schedule. Its departure time is unconfirmed. "
            if result["mode"] == "live" and result["nextServices"]:
                text += "Scheduled alternatives (IST): " + ", ".join(
                    f'{s["train"]} on {datetime.fromtimestamp(int(s["depEpoch"]), IST):%Y-%m-%d %H:%M} '
                    f'(platform {s["platform"]})' for s in result["nextServices"]) + ". "
            if result["dataStale"]:
                text += "The last report is stale. The estimate is uncertain. "
            if result["mode"] == "simulated":
                text = "Simulation only. Train positions, services and risk are illustrative. " + text
            public = {key: value for key, value in result.items() if key != "riderProfile"}
            message = {"eventId": alert["eventId"], "previousState": last_state, **public,
                       "message": text + "Confirm departures with station announcements. Do not run."}
            boto3.client("sns").publish(
                TopicArn=os.environ["ALERT_TOPIC_ARN"],
                Subject=(f"Fog Mode demo: risk eased from {last_state} to {state}" if recovery
                         else f"Fog Mode demo: {state} connection risk"), Message=encode(message),
                MessageAttributes={"tripId": {"DataType": "String", "StringValue": trip_id}})
            return result
        except Exception:
            release_alert(trip, alert, last_epoch, last_state, t)
            raise
    return view(trip, t)


def invoke_evaluate(trip_id):
    result = boto3.client("lambda").invoke(FunctionName=os.environ["EVALUATE_FUNCTION"],
                                           InvocationType="RequestResponse", Payload=encode({"tripId": trip_id}).encode())
    if result.get("FunctionError"):
        raise RuntimeError("Evaluation Lambda failed")
    return json.loads(result["Payload"].read())


@route_api
def create_trip(event, owner):
    return view(create(body(event), owner))


@route_api
def trip_state(event, owner):
    trip_id = (event.get("pathParameters") or {}).get("tripId") or (event.get("queryStringParameters") or {}).get("tripId")
    if not trip_id:
        raise InvalidRequest("tripId required")
    if trip_id == "mock":
        return json.loads(Path(__file__).with_name("mock_trip_state.json").read_text())
    return view(accessible_trip(trip_id, owner))


def next_poll_epoch(trip, t):
    if is_real(trip):
        return live_trips.next_poll(trip, t)
    arrival = int(trip["leg1"]["scheduledArrivalEpoch"]) + int(trip["simDelayMin"]) * 60
    return t + (60 if arrival - t <= 25 * 60 else 300)


@route_api
def simulator(event, owner):
    data = body(event)
    action = (event.get("pathParameters") or {}).get("action")
    trip = accessible_trip(data.get("tripId"), owner)
    if trip["mode"].partition("#")[0] in {"live", "replay"} or (trip["mode"].partition("#")[0] == "hybrid" and action != "delay"):
        raise InvalidRequest("Live data cannot be injected, frozen or reset; what-if only permits delay overlays")
    if trip["completed"] and action != "reset":
        raise InvalidRequest("Trip has ended; reset or create a new trip")
    t = now()
    if action == "delay":
        add = integer(data.get("addMinutes"), "addMinutes")
        if not -120 <= add <= 120:
            raise InvalidRequest("addMinutes must be between -120 and 120")
        trip["simDelayMin"] = min(180, max(0, int(trip["simDelayMin"]) + add))
    elif action == "freeze":
        if not isinstance(data.get("freeze"), bool):
            raise InvalidRequest("freeze must be boolean")
        trip["frozen"] = data["freeze"]
    elif action == "reset":
        elapsed = t - int(trip["createdAt"])
        trip["leg1"]["scheduledArrivalEpoch"] += elapsed
        trip["leg2"]["scheduledDepartureEpoch"] += elapsed
        trip.update(createdAt=t, expiresAt=int(trip["leg2"]["scheduledDepartureEpoch"]) + 7200,
                    simDelayMin=0, onwardDelayMin=0, frozen=False, completed=False, state="CLEAR", pMiss=0,
                    pendingState=None, streak=0, lastAlertEpoch=0, lastAlertState="CLEAR", nextServices=[])
        trip.pop("amberSinceEpoch", None)
        trip.pop("lastAlertId", None)
        trip.pop("pendingAlert", None)
    else:
        raise InvalidRequest("Unknown action")
    trip["nextPollEpoch"] = next_poll_epoch(trip, t)
    replace_trip(trip)
    refresh_feed(trip, t)
    return invoke_evaluate(trip["tripId"])


def poller(event, context):
    t = now()
    # A conditional lease also works on accounts without Lambda reservations.
    # It outlives the 30s function timeout and expires before the next tick.
    cache = table("FEED_TABLE")
    key = {"trainKey": "__poller__"}
    owner = uuid.uuid4().hex
    try:
        cache.put_item(Item={**key, "leaseId": owner, "expiresAt": t + 45},
                       ConditionExpression="attribute_not_exists(trainKey) OR expiresAt <= :t",
                       ExpressionAttributeValues={":t": t})
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return {"processed": 0}
        raise
    try:
        return poll_due_trips(t)
    finally:
        cache.delete_item(Key=key, ConditionExpression="leaseId = :owner",
                          ExpressionAttributeValues={":owner": owner})


def poll_due_trips(t):
    trips = table("TRIPS_TABLE")
    # Rotate the first shard so a busy prefix doesn't always go first.
    keys = [f"simulated#{(t // 60 + offset) % POLL_SHARDS}" for offset in range(POLL_SHARDS)]
    for mode in ("live", "hybrid", "replay"):
        if live_trips.allowed_mode(mode):
            keys.extend(f"{mode}#{(t // 60 + offset) % POLL_SHARDS}" for offset in range(POLL_SHARDS))
    keys.append("simulated")  # Drain legacy items as they become due.
    return {"processed": sum(poll_partition(trips, key, t) for key in keys)}


def poll_partition(trips, partition, t):
    params = {"IndexName": "DueTrips",
              "KeyConditionExpression": Key("mode").eq(partition) & Key("nextPollEpoch").lte(t)}
    processed = 0
    while True:
        page = trips.query(**params)
        for key in page["Items"]:
            # Index entries are eventually consistent. Read the current version
            # before claiming due work and tolerate concurrent resets / TTL.
            trip = trips.get_item(Key={"tripId": key["tripId"]}, ConsistentRead=True).get("Item")
            if (not trip or trip["mode"] != partition or "nextPollEpoch" not in trip
                    or int(trip["nextPollEpoch"]) > t):
                continue
            try:
                if trip["completed"] or int(trip["expiresAt"]) <= t:
                    trip.pop("nextPollEpoch")
                    replace_trip(trip)
                    continue
                reconcile_email(trip, t)
                trip["nextPollEpoch"] = next_poll_epoch(trip, t)
                replace_trip(trip)
                refresh_feed(trip, t)
                evaluate(trip["tripId"], t)
            except ClientError as exc:
                if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                    continue
                raise
            processed += 1
        if "LastEvaluatedKey" not in page:
            break
        params["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    return processed


def evaluate_handler(event, context):
    return evaluate(event["tripId"])


def seed_handler(event, context):
    for station in STATIONS:
        save("STATIONS_TABLE", station)
    for service in SERVICES:
        save("TIMETABLE_TABLE", service)
    return {"stations": len(STATIONS), "services": len(SERVICES)}


# SAM requires two-argument entrypoints for API handlers.
def create_handler(event, context):
    return create_trip(event)


@route_api
def planner_trains(event, owner):
    data = body(event)
    try:
        return {"trains": live_trips.search(rail_feed(), data)}
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidRequest("Invalid train search or disabled feed") from exc


def planner_handler(event, context):
    return planner_trains(event)


def state_handler(event, context):
    return trip_state(event)


def simulator_handler(event, context):
    return simulator(event)
