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
from decimal import Decimal
from functools import lru_cache
from boto3.dynamodb.conditions import Key
import boto3
from botocore.exceptions import ClientError
from risk import assess, transition, walking_p80, PROFILES, ORDER
from seed_data import INBOUND_STOPS_KM, STATIONS, SERVICES

LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)
STALE_AFTER_SECONDS = 300
# Keep the existing DueTrips key schema. Only the stored mode is suffixed.
POLL_SHARDS = 8
DEMO_ROUTE = {"originId": "BGM", "interchangeId": "UBL", "destinationId": "SBC"}


def poll_key(trip_id):
    return f"simulated#{int(trip_id[:8], 16) % POLL_SHARDS}"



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
    return {"statusCode": status, "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"}, "body": encode(body)}


def body(event):
    data = json.loads(event.get("body") or "{}") if "body" in event else event
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    return data


def route_api(fn):
    def wrapped(event, context=None):
        try:
            return response(200, fn(event))
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            return response(400, {"error": str(exc)})
        except LookupError:
            return response(404, {"error": "Trip or station not found"})
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return response(409, {"error": "Concurrent update; retry"})
            LOG.error("AWS operation failed: %s", exc.response["Error"]["Code"])
            return response(503, {"error": "Backend temporarily unavailable"})
    return wrapped


def trip_by_id(trip_id):
    trip = load("TRIPS_TABLE", {"tripId": trip_id})
    if not trip:
        raise LookupError()
    return trip


def station_for(trip):
    route = route_for(trip)
    if route != DEMO_ROUTE:
        return simulated_interchange(route)
    station = load("STATIONS_TABLE", {"stationId": trip["interchangeId"]})
    if not station:
        raise LookupError()
    return station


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
    if not isinstance(email, str) or len(email) > 254 or not email.isascii():
        raise ValueError("Invalid alert email")
    local, _, domain = email.partition("@")
    if (not re.fullmatch(r"[a-zA-Z0-9_%+'!#$&*/=?^\x60{|}~.-]{1,64}", local)
            or local.startswith(".") or local.endswith(".") or ".." in local
            or not re.fullmatch(r"(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}", domain)):
        raise ValueError("Invalid alert email")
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


def reconcile_email(trip, t):
    if "pendingEmailDigest" not in trip:
        return
    try:
        status = link_subscription(trip["pendingEmailDigest"], trip["tripId"], t)
    except ClientError as exc:
        LOG.warning("Email linking deferred: %s", exc.response["Error"]["Code"])
        return
    if status == "subscribed":
        trip["emailStatus"] = status
        del trip["pendingEmailDigest"]


def create(data):
    profile = data.get("riderProfile", "normal")
    if profile not in PROFILES:
        raise ValueError("riderProfile must be normal, luggage or step-free")
    if data.get("mode", "simulated") != "simulated":
        raise ValueError("Only simulated mode is supported in this release")
    leg1, leg2 = data["leg1"], data["leg2"]
    arrival, departure = int(leg1["scheduledArrivalEpoch"]), int(leg2["scheduledDepartureEpoch"])
    t = now()
    if not t - 60 <= arrival <= t + 24 * 3600 or not arrival < departure <= arrival + 6 * 3600:
        raise ValueError("Provide a future arrival within 24h and subsequent departure within 6h")
    route = route_for(data)
    for key, code in route.items():
        if not isinstance(code, str) or code not in directory():
            raise ValueError(f"Unknown station code for {key}")
    if len(set(route.values())) != 3:
        raise ValueError("Choose three different stations")
    if route == DEMO_ROUTE and not load("STATIONS_TABLE", {"stationId": route["interchangeId"]}):
        raise ValueError("Station seed data missing")
    trip_id = uuid.uuid4().hex
    trip = {"tripId": trip_id, "version": 0, "mode": poll_key(trip_id), "state": "CLEAR",
            "riderProfile": profile, **route, "routeId": route["interchangeId"] + "-" + route["destinationId"],
            "leg1": {"train": str(leg1["train"])[:20], "scheduledArrivalEpoch": arrival},
            "leg2": {"train": str(leg2["train"])[:20], "scheduledDepartureEpoch": departure,
                     "platform": str(leg2.get("platform", "3"))[:10]},
            "createdAt": t, "expiresAt": departure + 7200, "nextPollEpoch": t,
            "simDelayMin": 0, "onwardDelayMin": 0, "frozen": False, "pMiss": 0,
            "lastAlertState": "CLEAR", "lastAlertEpoch": 0, "streak": 0, "pendingState": None,
            "nextServices": [], "completed": False}
    if "email" in data:
        subscribe_email(data["email"], trip, t)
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
    return {"tripId": trip["tripId"], "state": trip["state"], "pMiss": float(trip["pMiss"]),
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
    if trip["completed"]:
        return view(trip, t)
    station, feed = station_for(trip), cache_for(trip)
    if not feed:
        raise ValueError("No feed report")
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
    last_state = trip.get("lastAlertState", "CLEAR")
    last_epoch = int(trip["lastAlertEpoch"])
    state_change = state != last_state
    changed_services = old_services != services and state != "CLEAR" and trip["state"] == state
    alert = trip.get("pendingAlert")
    if alert and alert["state"] != state:
        trip.pop("pendingAlert")
        alert = None
    # Retry the same event after a failed publish. A warning that never went
    # out cannot produce a recovery, and an explicit reset clears the history.
    if (state_change or changed_services) and not alert:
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
    trip["completed"] = t >= actual_arrival and not trip["frozen"]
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
            if result["dataStale"]:
                text += "The last report is stale. The estimate is uncertain. "
            message = {"eventId": alert["eventId"], "previousState": last_state, **result,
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
def create_trip(event):
    return view(create(body(event)))


@route_api
def trip_state(event):
    trip_id = (event.get("pathParameters") or {}).get("tripId") or (event.get("queryStringParameters") or {}).get("tripId")
    if not trip_id:
        raise ValueError("tripId required")
    if trip_id == "mock":
        return json.loads(Path(__file__).with_name("mock_trip_state.json").read_text())
    return view(trip_by_id(trip_id))


def next_poll_epoch(trip, t):
    arrival = int(trip["leg1"]["scheduledArrivalEpoch"]) + int(trip["simDelayMin"]) * 60
    return t + (60 if arrival - t <= 25 * 60 else 300)


@route_api
def simulator(event):
    data = body(event)
    action = (event.get("pathParameters") or {}).get("action")
    trip = trip_by_id(data["tripId"])
    if trip["completed"] and action != "reset":
        raise ValueError("Trip has ended; reset or create a new trip")
    t = now()
    if action == "delay":
        add = int(data["addMinutes"])
        if not -120 <= add <= 120:
            raise ValueError("addMinutes must be between -120 and 120")
        trip["simDelayMin"] = min(180, max(0, int(trip["simDelayMin"]) + add))
    elif action == "freeze":
        if not isinstance(data["freeze"], bool):
            raise ValueError("freeze must be boolean")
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
        raise ValueError("Unknown action")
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


def state_handler(event, context):
    return trip_state(event)


def simulator_handler(event, context):
    return simulator(event)
