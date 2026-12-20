"""Demo seeds. Distances from Indian Railways Southern Zone timetable 2018, route via UBL; BGM origin."""
# Simulated L1 calling points after BGM (LD, DWR, UBL), from web/public/data/stations.json.
INBOUND_STOPS_KM = (51.205, 121.585, 142)

STATIONS = [
    {"stationId": "BGM", "name": "Belagavi", "distanceKm": 0, "walkMean": 5, "walkSpread": 2, "platformChangeProb": .1},
    {"stationId": "UBL", "name": "Hubballi", "distanceKm": 142, "walkMean": 6, "walkSpread": 2, "platformChangeProb": .15},
    {"stationId": "SBC", "name": "Bengaluru", "distanceKm": 611, "walkMean": 9, "walkSpread": 3, "platformChangeProb": .15},
]
SERVICES = [
    {"routeId": "UBL-SBC", "offsetMin": 0, "train": "L2", "platform": "3"},
    {"routeId": "UBL-SBC", "offsetMin": 35, "train": "L3", "platform": "2"},
    {"routeId": "UBL-SBC", "offsetMin": 70, "train": "L4", "platform": "1"},
    {"routeId": "UBL-SBC", "offsetMin": 120, "train": "L5", "platform": "2"},
]
