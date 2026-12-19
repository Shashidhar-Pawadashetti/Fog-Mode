"""Lambda handlers. Internal storage uses Decimal; external JSON uses numbers."""
import json
import logging
import math
import os
from pathlib import Path
import time
import uuid
from decimal import Decimal
from boto3.dynamodb.conditions import Key
import boto3
from botocore.exceptions import ClientError
from risk import assess, transition, walking_p80, PROFILES, ORDER
from seed_data import STATIONS, SERVICES

LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)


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
            LOG.exception("AWS operation failed")
            return response(503, {"error": "Backend temporarily unavailable"})
    return wrapped


def trip_by_id(trip_id):
    trip = load("TRIPS_TABLE", {"tripId": trip_id})
    if not trip:
        raise LookupError()
    return trip


def station_for(trip):
    station = load("STATIONS_TABLE", {"stationId": trip["interchangeId"]})
    if not station:
        raise LookupError()
    return station


def cache_for(trip):
    return load("FEED_TABLE", {"trainKey": trip["tripId"]}) or {}


def replace_trip(trip):
    """Optimistic concurrency for poller and simulator writes."""
    previous = int(trip.get("version", 0))
    trip["version"] = previous + 1
    table("TRIPS_TABLE").put_item(Item=to_db(trip), ConditionExpression="#v = :v",
                                  ExpressionAttributeNames={"#v": "version"},
                                  ExpressionAttributeValues={":v": previous})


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
    station_id = data.get("interchangeId", "UBL")
    if station_id != "UBL":
        raise ValueError("Demo corridor interchange is UBL (Hubballi)")
    station = load("STATIONS_TABLE", {"stationId": station_id})
    if not station:
        raise ValueError("Station seed data missing")
    trip = {"tripId": uuid.uuid4().hex, "version": 0, "mode": "simulated", "state": "CLEAR",
            "riderProfile": profile, "interchangeId": station_id, "routeId": "UBL-SBC",
            "leg1": {"train": str(leg1["train"])[:20], "scheduledArrivalEpoch": arrival},
            "leg2": {"train": str(leg2["train"])[:20], "scheduledDepartureEpoch": departure,
                     "platform": str(leg2.get("platform", "3"))[:10]},
            "createdAt": t, "expiresAt": departure + 7200, "nextPollEpoch": t,
            "simDelayMin": 0, "onwardDelayMin": 0, "frozen": False, "pMiss": 0,
            "lastEvaluatedReport": -1, "lastAlertEpoch": 0, "streak": 0, "pendingState": None,
            "nextServices": [], "completed": False}
    save("TRIPS_TABLE", trip)
    refresh_feed(trip, t)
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
            "dataAgeMin": round(max(0, t - last_report) / 60, 2), "mode": trip["mode"],
            "interchange": {"station": station["name"], "distanceKm": float(station["distanceKm"])},
            "leg1": {"train": trip["leg1"]["train"], "delayMin": int(feed.get("reportedDelayMin", 0)),
                     "etaEpoch": int(feed.get("etaEpoch", trip["leg1"]["scheduledArrivalEpoch"])),
                     "lastReportEpoch": last_report, "positionKm": float(feed.get("positionKm", 0)),
                     "positionIsLive": False},
            "leg2": {"train": trip["leg2"]["train"], "depEpoch": int(trip["leg2"]["scheduledDepartureEpoch"]) + int(trip["onwardDelayMin"]) * 60,
                     "platform": trip["leg2"]["platform"], "positionKm": float(station["distanceKm"])},
            "nextServices": trip.get("nextServices", [])}


def alternatives(trip, arrival, station):
    walk = walking_p80(float(station["walkMean"]), float(station["walkSpread"]), trip["riderProfile"])
    cutoff = arrival + math.ceil(walk * 60)
    planned_departure = int(trip["leg2"]["scheduledDepartureEpoch"])
    items = table("TIMETABLE_TABLE").query(KeyConditionExpression=Key("routeId").eq(trip["routeId"]))["Items"]
    return [{"train": s["train"], "depEpoch": planned_departure + int(s["offsetMin"]) * 60,
             "platform": s["platform"]} for s in items
            if int(s["offsetMin"]) > 0 and planned_departure + int(s["offsetMin"]) * 60 >= cutoff][:2]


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
    # A frozen feed may never supply fresh readings. Evaluate uncertainty each minute,
    # but do not count duplicate evaluations in the same minute toward the streak.
    reading = str(t // 60) + ":" + feed["reportId"]
    p = assess((int(trip["leg2"]["scheduledDepartureEpoch"]) - int(trip["leg1"]["scheduledArrivalEpoch"])) / 60,
               int(feed["reportedDelayMin"]), age, 1, float(station["walkMean"]),
               float(station["walkSpread"]), float(station["platformChangeProb"]),
               trip["riderProfile"], int(trip["onwardDelayMin"]))
    departure = int(trip["leg2"]["scheduledDepartureEpoch"]) + int(trip["onwardDelayMin"]) * 60
    state, pending, streak = trip["state"], trip.get("pendingState"), int(trip["streak"])
    if reading != trip.get("lastEvaluatedReport"):
        state, pending, streak = transition(state, p, (arrival - t) / 60, trip["riderProfile"],
                                            pending, streak, certain=(age <= 1 and arrival >= departure))
    services = alternatives(trip, max(arrival, t), station)
    old_services = trip.get("nextServices", [])
    escalation = ORDER[state] > ORDER[trip["state"]]
    changed = old_services != services and state != "CLEAR" and trip["state"] != "CLEAR"
    if state == "CLEAR":
        trip.pop("pendingAlert", None)
    elif escalation or changed:
        trip["pendingAlert"] = {"state": state, "services": services, "eventId": uuid.uuid4().hex}
    alert = trip.get("pendingAlert")
    if alert and alert["state"] != state:
        trip.pop("pendingAlert", None)
        alert = None
    publish = bool(alert and t - int(trip["lastAlertEpoch"]) >= int(os.getenv("ALERT_COOLDOWN_SECONDS", "300")))
    # Reserve the alert using the same conditional write. Standard SNS is at-least-once;
    # an interrupted publish can lose an alert; see README before production use.
    if publish:
        trip["lastAlertEpoch"] = t
        trip.pop("pendingAlert", None)
    trip.update(state=state, pMiss=p, pendingState=pending, streak=streak,
                lastEvaluatedReport=reading, nextServices=services)
    actual_arrival = int(trip["leg1"]["scheduledArrivalEpoch"]) + int(trip["simDelayMin"]) * 60
    trip["completed"] = t >= actual_arrival and not trip["frozen"]
    replace_trip(trip)
    if publish:
        message = {"eventId": alert["eventId"], "message": "Connection risk changed. Confirm departures with station announcements; do not run.",
                   **view(trip, t)}
        try:
            boto3.client("sns").publish(TopicArn=os.environ["ALERT_TOPIC_ARN"],
                                        Subject=f"Fog Mode demo: {state} connection risk", Message=encode(message))
        except ClientError:
            LOG.exception("SNS publish failed; alert was reserved to prevent duplicates")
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


@route_api
def simulator(event):
    data = body(event)
    action = (event.get("pathParameters") or {}).get("action")
    trip = trip_by_id(data["tripId"])
    if trip["completed"] and action != "reset":
        raise ValueError("Trip has ended; reset or create a new trip")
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
        trip.update(simDelayMin=0, frozen=False, completed=False, state="CLEAR", pMiss=0,
                    pendingState=None, streak=0, lastAlertEpoch=0, lastEvaluatedReport=-1, nextServices=[])
        trip.pop("pendingAlert", None)
    else:
        raise ValueError("Unknown action")
    t = now()
    trip["nextPollEpoch"] = t
    replace_trip(trip)
    refresh_feed(trip, t)
    return invoke_evaluate(trip["tripId"])


def poller(event, context):
    t = now()
    params = {}
    processed = 0
    while True:
        page = table("TRIPS_TABLE").scan(**params)
        for trip in page["Items"]:
            if trip["completed"] or int(trip["expiresAt"]) <= t or int(trip["nextPollEpoch"]) > t:
                continue
            arrival = int(trip["leg1"]["scheduledArrivalEpoch"]) + int(trip["simDelayMin"]) * 60
            trip["nextPollEpoch"] = t + (60 if arrival - t <= 25 * 60 else 300)
            try:
                replace_trip(trip)
            except ClientError as exc:
                if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                    continue
                raise
            refresh_feed(trip, t)
            invoke_evaluate(trip["tripId"])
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
