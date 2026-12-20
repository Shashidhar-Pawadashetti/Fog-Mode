"""Real-train trip planning and projection; the simulator remains independent."""
from datetime import datetime
import os

from railradar import (
    FeedUnavailable, IST, between_options, configured_feed, journey_date,
    map_live, onward_delay, poll_interval, schedule_leg, station_code,
)


def allowed_mode(mode):
    configured = os.getenv("FEED_MODE", "simulated")
    if configured not in {"simulated", "live", "hybrid", "replay"}:
        raise ValueError("Invalid server FEED_MODE")
    return mode == "replay" and configured == "replay" or mode == "simulated" or mode == "live" and configured in {"live", "hybrid"} or mode == "hybrid" and configured == "hybrid"


def provider(table):
    if not allowed_mode("live"):
        raise ValueError("Live train search is disabled on this backend")
    return configured_feed(table)


def search(feed, data):
    origin, destination = station_code(data["from"]), station_code(data["to"])
    day = journey_date(data["date"])
    if origin == destination:
        raise ValueError("Choose different stations")
    return between_options(feed.between(origin, destination, day), day)


def select_leg(feed, origin, destination, request):
    train, source_date = str(request["train"]), journey_date(request["journeyDate"])
    boarding_date = journey_date(request["boardingDate"])
    choices = search(feed, {"from": origin, "to": destination, "date": boarding_date})
    match = [item for item in choices if item["train"] == train and item["journeyDate"] == source_date]
    if len(match) != 1:
        raise ValueError("Choose a train from the dated train search")
    leg = schedule_leg(feed.schedule(train), train, source_date, origin, destination)
    if (leg["scheduledDepartureEpoch"] != match[0]["scheduledDepartureEpoch"]
            or leg["scheduledArrivalEpoch"] != match[0]["scheduledArrivalEpoch"]):
        raise ValueError("Provider schedule changed; search again")
    return leg, choices


def plan(feed, route, data):
    first, _ = select_leg(feed, route["originId"], route["interchangeId"], data["leg1"])
    second, options = select_leg(feed, route["interchangeId"], route["destinationId"], data["leg2"])
    # No fabricated departures or platforms. Same boarding-date alternatives only.
    later = [{"train": item["train"], "depEpoch": item["scheduledDepartureEpoch"], "platform": "unknown"}
             for item in options if item["scheduledDepartureEpoch"] > second["scheduledDepartureEpoch"]]
    return first, second, later


def project(feed, trip, t):
    first, second = trip["leg1"], trip["leg2"]
    interval = poll_interval(int(first["scheduledArrivalEpoch"]), t)
    if not interval:
        return {"source": "live", "reportAvailable": False, "riskAvailable": False,
                "feedStatus": "waiting_for_poll_window"}
    try:
        inbound = map_live(feed.live(first["train"], first["journeyDate"], interval), first, t)
    except FeedUnavailable:
        return {"source": "live", "reportAvailable": False, "riskAvailable": False,
                "feedStatus": "inbound_unavailable"}
    inbound.update(reportAvailable=True, riskAvailable=False, feedStatus="onward_unavailable")
    try:
        delay, timestamp = onward_delay(feed.live(second["train"], second["journeyDate"], interval), second, t)
    except FeedUnavailable:
        return inbound
    inbound.update(onwardDelayMin=delay, onwardReportEpoch=timestamp,
                   riskAvailable=True, feedStatus="available")
    if trip["mode"].partition("#")[0] == "hybrid":
        overlay = int(trip.get("simDelayMin", 0))
        inbound["reportedDelayMin"] += overlay
        inbound["etaEpoch"] += overlay * 60
        inbound["overlayDelayMin"] = overlay
    return inbound


def next_poll(trip, t):
    arrival = int(trip["leg1"]["scheduledArrivalEpoch"])
    interval = poll_interval(arrival, t)
    return t + interval if interval else arrival - 90 * 60
