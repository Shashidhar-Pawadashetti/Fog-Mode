"""Real-train trip planning and projection; the simulator remains independent."""
from datetime import date, timedelta
import os
from time import monotonic

from railradar import (
    FeedUnavailable, OnwardDisruption, between_options, configured_feed, journey_date,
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
    return verified_schedule(feed, origin, destination, match[0]), choices


def verified_schedule(feed, origin, destination, choice):
    train = choice["train"]
    leg = schedule_leg(feed.schedule(train), train, choice["journeyDate"], origin, destination)
    if any(leg[key] != choice[key] for key in ("scheduledDepartureEpoch", "scheduledArrivalEpoch")):
        raise ValueError("Provider schedule changed; search again")
    return leg


def plan(feed, route, data):
    # Leave time in the API request for saving the trip, even on provider retries.
    deadline = monotonic() + 15
    start, end = route["interchangeId"], route["destinationId"]
    first, _ = select_leg(feed, route["originId"], start, data["leg1"])
    second, options = select_leg(feed, start, end, data["leg2"])
    day = date.fromisoformat(data["leg2"]["boardingDate"])
    second["alternativesThrough"] = day.isoformat()
    # All optional lookups use the shared quota/cache, once at trip creation.
    # Replay only has synthetic services on its fixture dates.
    live = data.get("mode") in {"live", "hybrid"}
    if live and monotonic() < deadline:
        tomorrow = (day + timedelta(days=1)).isoformat()
        try:
            options += search(feed, {"from": start, "to": end, "date": tomorrow})
            second["alternativesThrough"] = tomorrow
        except FeedUnavailable:
            pass  # Keep the selected day's services and report the shorter window.

    later = []
    seen = set()
    for item in options:
        departure = item["scheduledDepartureEpoch"]
        key = (item["train"], departure)
        if departure <= second["scheduledDepartureEpoch"] or key in seen:
            continue
        seen.add(key)
        platform = "unknown"
        if live and len(later) < 2 and monotonic() < deadline:
            try:
                platform = verified_schedule(feed, start, end, item)["platform"]
            except (FeedUnavailable, ValueError, TypeError, KeyError, AttributeError):
                pass  # Never guess a platform when the timetable cannot be verified.
        later.append({"train": item["train"], "depEpoch": departure, "platform": platform})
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
    inbound.update(reportAvailable=True, riskAvailable=False)
    try:
        delay, timestamp = onward_delay(feed.live(second["train"], second["journeyDate"], interval), second, t)
        reason = "not_started" if timestamp is None else None
    except OnwardDisruption as exc:
        inbound["feedStatus"] = "onward_" + str(exc)
        return inbound
    except FeedUnavailable:
        # A validated timetable is still usable without a matching report.
        # Never manufacture an observation timestamp or an inbound delay.
        delay, timestamp, reason = 0, None, "no_report"
    inbound.update(onwardDelayMin=delay, onwardReportEpoch=timestamp,
                   riskAvailable=True, feedStatus="onward_assumed" if reason else "available")
    if reason:
        inbound["onwardAssumption"] = reason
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
