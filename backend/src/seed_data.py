"""Simulated BGM-origin distances along the bundled corridor geometry, in km."""
HUB_KM = 142.107
DESTINATION_KM = 611.694
# Simulated L1 calling points after BGM (LD, DWR, UBL), from web/public/data/stations.json.
INBOUND_STOPS_KM = (51.205, 121.585, HUB_KM)

STATIONS = [
    {"stationId": "BGM", "name": "Belagavi", "distanceKm": 0, "walkMean": 5, "walkSpread": 2, "platformChangeProb": .1},
    {"stationId": "UBL", "name": "Hubballi", "distanceKm": HUB_KM, "walkMean": 6, "walkSpread": 2, "platformChangeProb": .15},
    {"stationId": "SBC", "name": "Bengaluru", "distanceKm": DESTINATION_KM, "walkMean": 9, "walkSpread": 3, "platformChangeProb": .15},
]
SERVICES = [
    {"routeId": "UBL-SBC", "offsetMin": 0, "train": "L2", "platform": "3"},
    {"routeId": "UBL-SBC", "offsetMin": 35, "train": "L3", "platform": "2"},
    {"routeId": "UBL-SBC", "offsetMin": 70, "train": "L4", "platform": "1"},
    {"routeId": "UBL-SBC", "offsetMin": 120, "train": "L5", "platform": "2"},
]
