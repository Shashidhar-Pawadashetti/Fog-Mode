"""Lambda handlers. Internal storage uses Decimal; external JSON uses numbers."""
import json
import logging
import math
import os
from pathlib import Path
import re
import time
import uuid
from decimal import Decimal
from functools import lru_cache
from boto3.dynamodb.conditions import Key
import boto3
from botocore.exceptions import BotoCoreError, ClientError
from risk import assess, transition, walking_p80, PROFILES, ORDER
from seed_data import INBOUND_STOPS_KM, STATIONS, SERVICES

LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)
STALE_AFTER_SECONDS = 300
DEMO_ROUTE = {"originId": "BGM", "interchangeId": "UBL", "destinationId": "SBC"}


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
        return simulated_interchange(route)
    station = load("STATIONS_TABLE", {"stationId": trip["interchangeId"]})
    if not station:
        raise MissingRecord()
    return station


def cache_for(trip):
    return load("FEED_TABLE", {"trainKey": trip["tripId"]}) or {}


def replace_trip(trip):
    """Optimistic concurrency for poller and simulator writes."""
    if trip["completed"]:
        trip.pop("nextPollEpoch", None)  # Remove from the sparse due-time index.
    previous = int(trip.get("version", 0))
    trip["version"] = previous + 1
    table("TRIPS_TABLE").put_item(Item=to_db(trip), ConditionExpression="#v = :v",
                                  ExpressionAttributeNames={"#v": "version"},
                                  ExpressionAttributeValues={":v": previous})


def subscribe_email(email, trip_id, t):
    """Keep recipient addresses in SNS only. One endpoint can monitor several trips."""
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
    sns = boto3.client("sns")
    topic = os.environ["ALERT_TOPIC_ARN"]
    # SNS deduplicates by topic and endpoint. Preserve other active trips when
    # a confirmed recipient starts another journey on this topic.
    for page in sns.get_paginator("list_subscriptions_by_topic").paginate(TopicArn=topic):
        for sub in page["Subscriptions"]:
            if sub["Protocol"] != "email" or sub["Endpoint"] != endpoint:
                continue
            arn = sub["SubscriptionArn"]
            if not arn.startswith("arn:"):
                raise InvalidRequest("Confirm the pending SNS subscription before adding another trip")
            attrs = sns.get_subscription_attributes(SubscriptionArn=arn)["Attributes"]
            ids = json.loads(attrs.get("FilterPolicy", "{}")).get("tripId", [])
            active = []
            for previous_id in ids:
                previous = load("TRIPS_TABLE", {"tripId": previous_id})
                if previous and int(previous["expiresAt"]) > t:
                    active.append(previous_id)
            sns.set_subscription_attributes(SubscriptionArn=arn, AttributeName="FilterPolicy",
                                            AttributeValue=encode({"tripId": active + [trip_id]}))
            return
    sns.subscribe(TopicArn=topic, Protocol="email", Endpoint=endpoint,
                  Attributes={"FilterPolicy": encode({"tripId": [trip_id]})})


def create(data, owner):
    if not isinstance(owner, str) or not owner.strip():
        raise MissingIdentity()
    profile = data.get("riderProfile", "normal")
    if not isinstance(profile, str) or profile not in PROFILES:
        raise InvalidRequest("riderProfile must be normal, luggage or step-free")
    if data.get("mode", "simulated") != "simulated":
        raise InvalidRequest("Only simulated mode is supported in this release")
    leg1, leg2 = data.get("leg1"), data.get("leg2")
    if not isinstance(leg1, dict) or not isinstance(leg2, dict):
        raise InvalidRequest("Both leg1 and leg2 are required")
    arrival = integer(leg1.get("scheduledArrivalEpoch"), "scheduledArrivalEpoch")
    departure = integer(leg2.get("scheduledDepartureEpoch"), "scheduledDepartureEpoch")
    t = now()
    if not t - 60 <= arrival <= t + 24 * 3600 or not arrival < departure <= arrival + 6 * 3600:
        raise InvalidRequest("Provide a future arrival within 24h and subsequent departure within 6h")
    route = route_for(data)
    for key, code in route.items():
        if not isinstance(code, str) or code not in directory():
            raise InvalidRequest(f"Unknown station code for {key}")
    if len(set(route.values())) != 3:
        raise InvalidRequest("Choose three different stations")
    if route == DEMO_ROUTE and not load("STATIONS_TABLE", {"stationId": route["interchangeId"]}):
        raise RuntimeError("Station seed data missing")
    trip = {"tripId": uuid.uuid4().hex, "ownerId": owner, "version": 0, "mode": "simulated", "state": "CLEAR",
            "riderProfile": profile, **route, "routeId": route["interchangeId"] + "-" + route["destinationId"],
            "leg1": {"train": label(leg1.get("train"), "train", 20), "scheduledArrivalEpoch": arrival},
            "leg2": {"train": label(leg2.get("train"), "train", 20), "scheduledDepartureEpoch": departure,
                     "platform": label(leg2.get("platform", "3"), "platform", 10)},
            "createdAt": t, "expiresAt": departure + 7200, "nextPollEpoch": t,
            "simDelayMin": 0, "onwardDelayMin": 0, "frozen": False, "pMiss": 0,
            "lastAlertState": "CLEAR", "lastAlertEpoch": 0, "streak": 0, "pendingState": None,
            "nextServices": [], "completed": False}
    # Ownership is mandatory now, so record demo alert eligibility separately.
    if alerts_enabled():
        trip["demoAlerts"] = True
    if "email" in data:
        subscribe_email(data["email"], trip["tripId"], t)
    refresh_feed(trip, t)
    save("TRIPS_TABLE", trip)
    return trip


def refresh_feed(trip, t):
    existing = cache_for(trip)
    if trip["frozen"] and existing:
        return existing
    arrival = int(trip["leg1"]["scheduledArrivalEpoch"]) + int(trip["simDelayMin"]) * 60
    station = station_for(trip)
    duration = max(60, arrival - int(trip["createdAt"]))
    progress = max(0, min(1, (t - int(trip["createdAt"])) / duration))
    feed = {"trainKey": trip["tripId"], "reportedDelayMin": int(trip["simDelayMin"]),
            "lastReportEpoch": t, "reportId": uuid.uuid4().hex,
            "positionKm": round(float(station["distanceKm"]) * progress, 3),
            "etaEpoch": arrival, "expiresAt": int(trip["expiresAt"]), "source": "simulated"}
    save("FEED_TABLE", feed)
    return feed


def view(trip, t=None):
    t = now() if t is None else t
    station = station_for(trip)
    feed = cache_for(trip)
    last_report = int(feed.get("lastReportEpoch", trip["createdAt"]))
    return {"tripId": trip["tripId"], "riderProfile": trip["riderProfile"],
            "state": trip["state"], "pMiss": float(trip["pMiss"]),
            "dataAgeMin": round(max(0, t - last_report) / 60, 2), "mode": trip["mode"],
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


def alternatives(trip, arrival, station):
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
    if not feed:
        raise RuntimeError("No feed report")
    age = max(0, (t - int(feed["lastReportEpoch"])) / 60)
    arrival = int(feed["etaEpoch"])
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
    escalation = ORDER[state] > ORDER[trip["state"]]
    changed = old_services != services and state != "CLEAR" and trip["state"] != "CLEAR"
    if state == "CLEAR" or not alerts_enabled() or not trip.get("demoAlerts", "ownerId" not in trip):
        trip.pop("pendingAlert", None)
    elif escalation or changed:
        trip["pendingAlert"] = {"state": state, "services": services, "eventId": uuid.uuid4().hex}
    alert = trip.get("pendingAlert")
    if alert and alert["state"] != state:
        trip.pop("pendingAlert", None)
        alert = None
    last_state = trip.get("lastAlertState", "CLEAR")
    last_epoch = int(trip["lastAlertEpoch"])
    cooldown = int(os.getenv("ALERT_COOLDOWN_SECONDS", "300"))
    publish = bool(alert and (ORDER[alert["state"]] > ORDER[last_state] or t - last_epoch >= cooldown))
    if publish:
        trip.update(lastAlertEpoch=t, lastAlertState=state, lastAlertId=alert["eventId"])
        trip.pop("pendingAlert", None)
    trip.update(state=state, pMiss=p, pendingState=pending, streak=streak, nextServices=services)
    actual_arrival = int(trip["leg1"]["scheduledArrivalEpoch"]) + int(trip["simDelayMin"]) * 60
    trip["completed"] = t >= actual_arrival and not trip["frozen"]
    replace_trip(trip)
    if publish:
        try:
            result = view(trip, t)
            text = "Simulation only. Train positions, services and risk are illustrative. "
            if result["dataStale"]:
                text += "The last report is stale. The estimate is uncertain. "
            # Rider preferences belong in the authenticated API response only.
            public = {key: value for key, value in result.items() if key != "riderProfile"}
            message = {"eventId": alert["eventId"], **public,
                       "message": text + "Confirm departures with station announcements. Do not run."}
            boto3.client("sns").publish(
                TopicArn=os.environ["ALERT_TOPIC_ARN"],
                Subject=f"Fog Mode demo: {state} connection risk", Message=encode(message),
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
    arrival = int(trip["leg1"]["scheduledArrivalEpoch"]) + int(trip["simDelayMin"]) * 60
    return t + (60 if arrival - t <= 25 * 60 else 300)


@route_api
def simulator(event, owner):
    data = body(event)
    action = (event.get("pathParameters") or {}).get("action")
    trip = accessible_trip(data.get("tripId"), owner)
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
    params = {"IndexName": "DueTrips",
              "KeyConditionExpression": Key("mode").eq("simulated") & Key("nextPollEpoch").lte(t)}
    processed = 0
    while True:
        page = trips.query(**params)
        for key in page["Items"]:
            # Index entries are eventually consistent. Read the current version
            # before claiming due work and tolerate concurrent resets / TTL.
            trip = trips.get_item(Key={"tripId": key["tripId"]}, ConsistentRead=True).get("Item")
            if not trip or "nextPollEpoch" not in trip or int(trip["nextPollEpoch"]) > t:
                continue
            try:
                if trip["completed"] or int(trip["expiresAt"]) <= t:
                    trip.pop("nextPollEpoch")
                    replace_trip(trip)
                    continue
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
    return {"processed": processed}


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


def state_handler(event, context):
    return trip_state(event)


def simulator_handler(event, context):
    return simulator(event)
