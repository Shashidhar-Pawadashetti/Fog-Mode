"""Offline, accelerated schema-fixture replay for the local Moto server.

This is synthetic test data, not an actual train recording. No provider calls.
"""
from datetime import datetime, timedelta

from railradar import IST


class FixtureReplayFeed:
    def __init__(self, clock):
        self.clock = clock
        self.start = int(clock())
        base = datetime.fromtimestamp(self.start, IST).replace(second=0, microsecond=0)
        self.runs = [
            ("90001", "BGM", "UBL", base + timedelta(minutes=1), base + timedelta(minutes=20), 0, 142),
            ("90002", "UBL", "SBC", base + timedelta(minutes=35), base + timedelta(hours=6), 0, 469),
            ("90003", "UBL", "SBC", base + timedelta(minutes=75), base + timedelta(hours=7), 0, 469),
        ]

    def between(self, origin, destination, boarding_date):
        return {"trains": [{"train": {"number": train, "name": "Synthetic replay train"},
                           "from": {"code": a, "departure": depart.strftime("%H:%M"), "day": 1},
                           "to": {"code": b, "arrival": arrive.strftime("%H:%M"),
                                  "day": 1 + (arrive.date() - depart.date()).days}}
                          for train,a,b,depart,arrive,_,_ in self.runs
                          if (a,b) == (origin,destination) and depart.date().isoformat() == boarding_date]}

    def schedule(self, train):
        for number,a,b,depart,arrive,start,end in self.runs:
            if number == train:
                return {"train": {"number": number}, "route": [
                    {"station": {"code": a}, "isHalt": True, "sequence": 1, "distance": start,
                     "departure": depart.strftime("%H:%M"), "departureDay": 1, "platform": "unknown"},
                    {"station": {"code": b}, "isHalt": True, "sequence": 2, "distance": end,
                     "arrival": arrive.strftime("%H:%M"), "arrivalDay": 1 + (arrive.date()-depart.date()).days,
                     "platform": "unknown"}]}
        raise ValueError("Only synthetic replay trains are available")

    def live(self, train, source_date, interval):
        elapsed = max(0, int(self.clock()) - self.start)
        stage = min(3, elapsed // 120)
        delay = [0, 12, 28, 0][stage] if train == "90001" else 0
        distance = min(142, 35 + elapsed / 12) if train == "90001" else 0
        return {"trainNumber": train, "startDate": source_date,
                "status": "RUNNING", "isLive": False,
                "lastUpdatedAt": datetime.fromtimestamp(int(self.clock()), IST).isoformat(),
                "delayMinutes": delay, "currentLocation": {"sequence": 1,
                "distanceFromOriginKm": distance, "isActualPosition": False},
                "route": [{"sequence": 1, "isHalt": True, "delayDeparture": 0},
                          {"sequence": 2, "isHalt": True, "delayArrival": delay}]}
