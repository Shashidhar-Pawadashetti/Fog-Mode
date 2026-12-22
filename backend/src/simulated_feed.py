"""Deterministic demo feed; no real-world telemetry."""
import uuid


class SimulatedFeed:
    def report(self, trip, t, station, existing):
        if trip["frozen"] and existing:
            return existing
        arrival = int(trip["leg1"]["scheduledArrivalEpoch"]) + int(trip["simDelayMin"]) * 60
        duration = max(60, arrival - int(trip["createdAt"]))
        progress = max(0, min(1, (t - int(trip["createdAt"])) / duration))
        return {"trainKey": trip["tripId"], "reportedDelayMin": int(trip["simDelayMin"]),
                "lastReportEpoch": t, "reportId": uuid.uuid4().hex,
                "positionKm": round(float(station["distanceKm"]) * progress, 3),
                "etaEpoch": arrival, "expiresAt": int(trip["expiresAt"]), "source": "simulated"}
