"""Synthetic demo seeds. Corridor distances must be synchronized with /web."""
STATIONS = [
    {"stationId": "BGM", "name": "Belagavi", "distanceKm": 0, "walkMean": 5, "walkSpread": 2, "platformChangeProb": .1},
    {"stationId": "UBL", "name": "Hubballi", "distanceKm": 71, "walkMean": 6, "walkSpread": 2, "platformChangeProb": .15},
    {"stationId": "SBC", "name": "Bengaluru", "distanceKm": 475, "walkMean": 9, "walkSpread": 3, "platformChangeProb": .15},
]
SERVICES = [
    {"routeId": "UBL-SBC", "offsetMin": 0, "train": "L2", "platform": "3"},
    {"routeId": "UBL-SBC", "offsetMin": 35, "train": "L3", "platform": "2"},
    {"routeId": "UBL-SBC", "offsetMin": 70, "train": "L4", "platform": "1"},
    {"routeId": "UBL-SBC", "offsetMin": 120, "train": "L5", "platform": "2"},
]
