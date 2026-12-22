"""Deterministic-by-default demo feed with optional patchy drops; no real-world telemetry."""
import random
import uuid

PATCHY_DROP_PROB = 0.35


class SimulatedFeed:
    def report(self, trip, t, station, existing, rng=None, *, force=False):
        # Manual simulator actions emit a report even in patchy mode. An
        # explicitly frozen feed is still frozen until the operator resumes it.
        if trip["frozen"] and existing:
            return existing
        if not force and trip.get("patchy") and existing and (rng or random).random() < PATCHY_DROP_PROB:
            return existing
        arrival = int(trip["leg1"]["scheduledArrivalEpoch"]) + int(trip["simDelayMin"]) * 60
        duration = max(60, arrival - int(trip["createdAt"]))
        progress = max(0, min(1, (t - int(trip["createdAt"])) / duration))
        return {"trainKey": trip["tripId"], "reportedDelayMin": int(trip["simDelayMin"]),
                "lastReportEpoch": t, "reportId": uuid.uuid4().hex,
                "positionKm": round(float(station["distanceKm"]) * progress, 3),
                "etaEpoch": arrival, "expiresAt": int(trip["expiresAt"]), "source": "simulated"}
