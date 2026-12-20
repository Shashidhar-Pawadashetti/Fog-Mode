"""Build both station directories together. See web/README.md for provenance."""
import argparse
import json
import math
import re
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

WEB = Path(__file__).resolve().parents[1]
CACHE = WEB / ".cache"
ATLAS = "https://data.bharatlas.com/transport/ir-stations-merged/r2/IR_Stations_Merged.geojson"
ITEMS = 'SELECT ?code ?loc ?name ?hi WHERE { ?item wdt:P5696 ?code; wdt:P625 ?loc; wdt:P17 wd:Q668; rdfs:label ?name . FILTER(lang(?name)="en") OPTIONAL { ?item rdfs:label ?hi . FILTER(lang(?hi)="hi") } }'

# Legacy timetable codes in the GIS feed. Keep these searchable without
# presenting a renamed station as two possible stops on the same journey.
RENAMED = {
    "CSTM": "CSMT", "HNZM": "NZM", "BCT": "MMCT", "ALD": "PRYJ",
    "BB": "CSMT", "COI": "ACOI", "BES": "BEAS", "JHS": "VGLJ", "UHP": "MCTM",
    "HBJ": "RKMP", "MUV": "BSBS", "MGS": "DDU", "FD": "AYC",
}
NAMES = {
    "CSMT": "Chhatrapati Shivaji Maharaj Terminus", "HWH": "Howrah Junction",
    "MAS": "Chennai Central", "NZM": "Hazrat Nizamuddin", "MMCT": "Mumbai Central",
    "DR": "Dadar Central", "DDR": "Dadar Western", "VGLJ": "Virangana Lakshmibai Jhansi Junction",
    "MCTM": "Martyr Captain Tushar Mahajan Udhampur",
    "PRYJ": "Prayagraj Junction", "DDU": "Pt Deen Dayal Upadhyaya Junction",
    "RKMP": "Rani Kamlapati", "AYC": "Ayodhya Cantt", "BSBS": "Banaras",
}
REGION_FIXES = {
    "AP": "Andhra Pradesh", "MH": "Maharashtra", "UP": "Uttar Pradesh",
    "UTTARPRADESH": "Uttar Pradesh", "UTTARPRDESH": "Uttar Pradesh",
    "TAMILNADU": "Tamil Nadu", "CHHATISGARH": "Chhattisgarh",
    "ANDHRAPRADESH": "Andhra Pradesh", "WESTBENGAL": "West Bengal",
    "UTTARAHAND": "Uttarakhand", "MAHARSHTRA": "Maharashtra",
    "WEST BANGAL": "West Bengal", "JAMMU AND KASHMIR": "Jammu and Kashmir",
}
EXCLUDE = re.compile(r"\b(block hut|cabin|yard|siding|rrts|metro|closed|disused|abandoned|goods shed|ibh\d*)\b", re.I)


RELOCATED = set("""
TCH MC KDMD GKV SSNR CMW NDPL KOHL KYR MPML OD CHI LKBL DJKR KUTL DOHM SIRD BAF SL
JRKN SGR MLH JTG BIC MUH NSA KARH BWP TRE NGB SUBR BAHP BANR PTPR MJPB KYBR KRTL
SUNM BDV LMU NWB PRDL GGSY IMLI DGD NJA RGA GAH BONA RAIR BAMR SRGP THV
""".split())


def fetch(filename, url, refresh):
    path = CACHE / filename
    if refresh or not path.exists():
        req = Request(url, headers={"User-Agent": "FogMode-station-directory/1.0 (https://github.com/Shashidhar-Pawadashetti/Fog-Mode)",
                                    "Accept": "application/sparql-results+json" if "sparql?" in url else "*/*"})
        with urlopen(req, timeout=120) as response:
            raw = response.read()
        data = json.loads(raw)
        path.write_bytes(raw)
        return data
    return json.loads(path.read_bytes())


def wikidata(filename, query, refresh):
    url = "https://query.wikidata.org/sparql?" + urlencode({"query": query, "format": "json"})
    rows = fetch(filename, url, refresh)["results"]["bindings"]
    return sorted(({k: v["value"] for k, v in row.items()} for row in rows), key=encode)


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def valid(code, point):
    return (code not in {"NULL", "X", "NBN"} and re.fullmatch("[A-Z][A-Z0-9]{0,5}", code or "")
            and 67.9 <= point[0] <= 97.5 and 7.95 <= point[1] <= 35.1)


def nearby(a, b):
    return math.dist(a, b) <= .018  # about 2 km


def clean(name):
    name = " ".join((name or "").split())
    name = re.sub(r"\s+(?:railway station.*|रेलवे स्टेशन)$", "", name, flags=re.I)
    return name.title() if name.isupper() else name



def regions_for(features):
    """Bucket boundary segments by latitude for fast point-in-polygon tests."""
    import unicodedata
    from collections import defaultdict

    segments = defaultdict(list)
    for feature in features:
        name = feature["properties"]["shapeName"]
        state = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
        geo = feature["geometry"]
        polygons = geo["coordinates"] if geo["type"] == "MultiPolygon" else [geo["coordinates"]]
        for polygon in polygons:
            for ring in polygon:
                for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
                    for band in range(int(min(y1, y2)*100), int(max(y1, y2)*100)+1):
                        segments[band].append((x1, y1, x2, y2, state))

    def lookup(point):
        x, y = point
        inside = set()
        for x1, y1, x2, y2, state in segments[int(y*100)]:
            if (y1 > y) != (y2 > y) and x < x1 + (y-y1)*(x2-x1)/(y2-y1):
                inside.symmetric_difference_update({state})
        return next(iter(inside)) if len(inside) == 1 else None

    return lookup


def merge(atlas, items, regions, osm):
    stations, blocked = {}, set()
    by_code = {}
    for item in items:
        code = item["code"]
        point = [round(float(n), 7) for n in item["loc"][6:-1].split()]
        if valid(code, point) and not EXCLUDE.search(item["name"]):
            by_code[code] = (point, item)

    def add(code, name, point, **details):
        stations[code] = {
            "id": -int("1" + code, 36), "code": code, "name": NAMES.get(code, name),
            "point": point, "kind": "station", "local": "", **details,
        }

    def alias(code, other):
        row = stations[code]
        if other and other.casefold() not in {code.casefold(), row["name"].casefold()}:
            values = row.setdefault("aliases", [])
            if other not in values:
                values.append(other)

    alternate = {}
    for feature in atlas:
        info = feature["properties"]
        code = info["stn_code"]
        point = feature["geometry"]["coordinates"][:2]
        if not code:
            continue
        code = {"PTRL HALT": "PTRL", "NEW-PRPI": "NPHR"}.get(code, code)
        if not valid(code, point):
            continue
        raw = clean(info["sttnname"])
        # The GIS layer sometimes joins a remote namesake by code alone.
        # Prefer the separate station point for large discrepancies corroborated
        # by the independent station directory. Never attach a distant label.
        if code in by_code and math.dist(point, by_code[code][0]) > .08 and code in RELOCATED:
            continue
        aligned = code in by_code and nearby(point, by_code[code][0])
        name = clean(info["label"]) if code == info["code"] and aligned else ""
        name = name or raw or clean(info["label"])
        remark = (info["remark"] or "").lower()
        category = re.sub(r"[\s-]", "", info["category"] or "").upper()
        if (not name or EXCLUDE.search(name) or (re.search(r"\bcabin\b", raw, re.I) and not aligned) or "closed" in remark
                or "not a passenger" in remark or "duplicate to be removed" in remark
                or category == "NOTINOPERATION"):
            blocked.add(code)
            continue
        state = (info["state"] or "").upper().strip()
        halt = "HALT" in (info["sttntype"] or "").upper() or category.startswith("HG") or "halt" in name.lower()
        add(code, name, point, kind="halt" if halt else "station")
        for key, value in (("state", REGION_FIXES.get(state, state.title())),
                           ("district", clean(info["district"])), ("zone", info["railway"])):
            if value and value.upper().strip() not in {"", "-", "NULL", "NA"}:
                stations[code][key] = value.strip()
        if category in {"NSG1", "NSG2", "A1"} or code in {"UJN", "BSL", "JHS"}:
            stations[code]["major"] = True
        if not EXCLUDE.search(raw):
            alias(code, raw)
        other = info["code"]
        if other and other != code and other in by_code and nearby(point, by_code[other][0]):
            alternate[code] = other

    # Merge only co-located matches. A code can refer to a different station
    # in the other dataset. Corridor codes take precedence for the demo.
    corridor_codes = {s["code"] for s in osm}
    for old, new in {**alternate, **RENAMED}.items():
        if old not in stations or old in corridor_codes:
            if new in stations and old in RENAMED:
                alias(new, old)
            continue
        if old not in RENAMED and (new in stations or old in by_code):
            continue
        row = stations.pop(old)
        previous_name = row["name"]
        if new not in stations:
            row.update(id=-int("1" + new, 36), code=new, name=NAMES.get(new, row["name"]))
            stations[new] = row
        alias(new, old)
        alias(new, previous_name)
        blocked.add(old)

    for code, (point, item) in by_code.items():
        if code in blocked or code in RENAMED:
            continue
        name = clean(item["name"])
        if code not in stations:
            add(code, name, point, kind="halt" if "halt" in name.lower() else "station")
        if nearby(stations[code]["point"], point):
            alias(code, name)
            stations[code]["local"] = clean(item.get("hi"))

    seen = set()
    for stop in sorted(osm, key=lambda s: ("km" not in s, not s["local"])):
        code = stop["code"]
        if not code or code in seen:
            continue
        seen.add(code)
        if code in stations and not nearby(stop["point"], stations[code]["point"]):
            if "km" not in stop:
                continue
            del stations[code]
        row = stations.setdefault(code, {})
        row.update(stop)
        row.setdefault("state", "Karnataka")

    # Join identical names only within the same station footprint.
    # Preserve separate sites with names shared across India.
    canonical = {}
    for code in sorted(stations, key=lambda c: (c not in seen, c not in by_code, c)):
        row = stations[code]
        name = re.sub(r"\W+", "", re.sub(r" junction$", "", row["name"].lower()))
        siblings = canonical.setdefault(name, [])
        neighbor = next((c for c in siblings if math.dist(row["point"], stations[c]["point"]) < .0045), None)
        if neighbor and code not in seen:
            alias(neighbor, code)
            for other in row.get("aliases", []):
                alias(neighbor, other)
            del stations[code]
        else:
            siblings.append(code)

    # Coastal points can lie just beyond the simplified shoreline.
    coastal = {"MRH": "Goa", "WPA": "Gujarat"}
    for code, row in stations.items():
        if "state" not in row:
            state = coastal.get(code) or regions(row["point"])
            if state:
                row["state"] = state
        if row.get("aliases"):
            row["aliases"] = sorted(set(row["aliases"]) - {row["name"], code})
            if not row["aliases"]:
                del row["aliases"]
    return [stations[c] for c in sorted(stations)]



ZONES = set("CR ECR ECOR ER KR KRCL NCR NER NFR NR NWR SCR SECR SER SR SWR WCR WR".split())


def supplement(rows, regions, nodes):
    """Fill gaps with named Indian Railways points only, ignoring metro systems."""
    codes = {s["code"] for s in rows}
    aliases = {a for s in rows for a in s.get("aliases", []) if a.isupper()}
    for node in sorted(nodes, key=lambda n: n["id"]):
        tags = node["tags"]
        code = tags["ref"].strip()
        point = [node["lon"], node["lat"]]
        if code in codes or code in aliases or not valid(code, point):
            continue
        name = clean(tags.get("name:en") or tags.get("name"))
        name = re.sub("^Railway Station ", "", name, flags=re.I)
        if not name or EXCLUDE.search(name):
            continue
        operator = tags.get("operator", "").strip().upper()
        network = tags.get("network", "").strip().upper()
        if (operator not in ZONES | {"INDIAN RAILWAYS"} and network not in {"IR", "INDIAN RAILWAYS"}
                and code not in {"DBHL", "PPV"}):
            continue
        if tags.get("station") in {"subway", "light_rail", "monorail"} or tags.get("status") in {
                "closed", "abandoned", "disused", "construction", "proposed"}:
            continue
        state = regions(point)
        if not state:
            continue
        local = tags.get("name:hi") or tags.get("name", "")
        row = {"id": node["id"], "code": code, "name": name, "point": point,
               "kind": tags["railway"], "state": state, "local": local if local != name else ""}
        if operator in ZONES:
            row["zone"] = operator
        rows.append(row)
        codes.add(code)
    rows.sort(key=lambda s: s["code"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="download fresh source data")
    args = parser.parse_args()
    CACHE.mkdir(exist_ok=True)
    metadata = json.loads((WEB / "scripts/karnataka.json").read_bytes())
    atlas = fetch("ir-atlas.geojson", ATLAS, args.refresh)["features"]
    items = wikidata("ir-wikidata.json", ITEMS, args.refresh)
    osm = metadata.pop("stations")
    boundaries = fetch("ir-states.geojson", "https://media.githubusercontent.com/media/wmgeolab/geoBoundaries/main/releaseData/gbOpen/IND/ADM1/geoBoundaries-IND-ADM1_simplified.geojson", args.refresh)
    regions = regions_for(boundaries["features"])
    stations = merge(atlas, items, regions, osm)
    extra = json.loads((WEB / "scripts/india-osm.json").read_bytes())
    supplement(stations, regions, extra["elements"])
    metadata["indiaOsmAsOf"] = extra["osm3s"]["timestamp_osm_base"]
    codes = {s["code"] for s in stations}
    if (len(codes) < 9000 or any(not s.get("state") or not s["name"] for s in stations) or len({s["id"] for s in stations}) != len(stations)
            or not {"BGM", "UBL", "SBC", "NDLS", "HWH", "CSMT", "MAS", "MAO", "SANG"} <= codes
            or sum("km" in s for s in osm) != sum("km" in s for s in stations)):
        raise ValueError("Unexpected coverage, identifiers or corridor stops. Check source data.")
    public = encode(metadata)[:-1] + ',"stations":[\n' + ",\n".join(map(encode, stations)) + "\n]}\n"
    lookup = "{\n" + ",\n".join(
        encode(s["code"]) + ":" + encode([s["name"], *s["point"]]) for s in stations
    ) + "\n}\n"
    (WEB / "public/data/stations.json").write_text(public, encoding="utf8", newline="\n")
    (WEB.parent / "backend/src/stations.json").write_text(lookup, encoding="utf8", newline="\n")
    print(f"{len(stations)} station codes, {sum('km' in s for s in stations)} mapped stops")


if __name__ == "__main__":
    main()
