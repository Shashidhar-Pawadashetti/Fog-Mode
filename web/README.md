# Fog Mode web

The default demo uses AWS. Start the [loopback signing proxy](../backend/README.md) with a demo profile and the deployed API stage URL. Run these commands in `web` with Node 22.12+ and npm.

```sh
npm ci
npm run dev
```

Open `http://127.0.0.1:5174/` and check the **Source: AWS** badge. Create a connection via Hubballi or select three stations anywhere in India. Enter an optional alert address, then confirm the Amazon SNS subscription if prompted by email. The API filters alerts by trip ID. The browser polls every 15 seconds and keeps the last snapshot visible if a refresh fails. No trip is created automatically. The badge identifies the selected backend. The train reports and later departures are simulated, even in AWS mode.

For the default connection, add 12 minutes of delay. Amber needs a second evaluation at least 60 seconds later. With the scheduler running this happens automatically, or click **New reading** after a minute. Add 15 more minutes for immediate Red. **Freeze** stops new telemetry. A separate stale warning appears at five minutes. **Reset** restarts both legs, even after arrival.

The app uses local railway geometry. [OpenFreeMap](https://openfreemap.org/quick_start/) supplies the online vector basemap and label fonts. The browser needs WebGL 2.

## Checks

```sh
npm test
npm run build
node scripts/cloud.mjs
npm run build -- --mode mock
node scripts/browser.mjs --preview
node scripts/journey.mjs --preview
node scripts/fog.mjs --preview
```

Run browser checks sequentially with Chrome installed. The cloud UI check uses a local API stub with the production build, so it sends no email. The three mock checks preview the separate `.cache/mock-dist` build on port 4173 or 4175 and save screenshots to the ignored `.cache` directory. Omit `--preview` to check `npm run dev -- --mode mock` on port 5173.

For a local backend test, stop the cloud dev server, activate the backend test environment, and run `python scripts/local_api.py` from `web`. In separate terminals run `npm run dev -- --mode integration` and then `node scripts/integration.mjs`. This uses the real evaluation code with Moto, waits a minute to check Amber, and sends no email.

## Data contract

Copy `.env.example` to `.env.local` for overrides and restart Vite. All VITE variables are public. Never include secrets.

- `VITE_DATA_SOURCE=cloud` is the default. The dev server forwards `/api` to the local signing proxy on port 3002. Use `--mode cloud` to override a local mock setting. Set `VITE_TRIP_ID` to open an existing trip. Leave it blank to start at the creation form.
- `VITE_DATA_SOURCE=mock` uses read-only `mocks/{clear,amber,red}.json`. Pick a starting fixture with `VITE_MOCK_STATE=CLEAR`, `AMBER` or `RED`.
- `VITE_DATA_SOURCE=http` reads from `VITE_TRIP_STATE_URL`, a full URL or origin-relative path containing `{tripId}`. Set `VITE_TRIP_ID` for a read-only monitor. Set `VITE_API_BASE_URL` to enable POST `/create-trip`, `/sim/delay`, `/sim/freeze` and `/sim/reset`.
- Lambda determines `state`, `pMiss` and `dataStale`. The frontend validates the JSON shape and requires the response ID to match the requested trip exactly.

## India station directory

The bundled snapshot contains 9,831 distinct station codes across 32 states and union territories. Use **India** to zoom out, or search by code, name, historical alias, region or available local label. Only major stations appear at the lowest zoom levels. Select a point for station details, then use **From here**, **Change here** or **To here** to add it to a new connection. **Fit corridor** or **Fit journey** returns to the active route.

In cloud and integration mode, choose **From**, **Change at** and **To** in **New connection**. Try NDLS → HWH → MAS. The app simulates a connection using the arrival and transfer minutes you supply. It cannot verify whether trains run between those stations. The map shows three locations for these trips. The BGM → UBL → SBC demo alone includes mapped train progress, intermediate calls and synthetic later services. Mock playback remains limited to the corridor timetable.

In a December 2026 cross-check, 7,244 of 7,311 distinct codes parsed from the [Indian Railways passenger list of 1 December 2022](https://indianrailways.gov.in/Railway_station_zone-category_wise_list.pdf) matched a primary code or alias. The PDF extraction was partial. The other 67 include locations marked closed and entries without a reliable match. This check measures overlap with a historical sample. It cannot establish current operating status or national completeness.

<details>
<summary>Unmatched station codes from the 2022 sample</summary>

The list includes PADI, marked closed in the OpenStreetMap extract, and SNMY, labelled as a marshalling yard. Other codes may have been renamed, may lack coordinates, or may reflect PDF extraction errors. Check current status and location before adding any of them.

```text
ALGU AMTA ANLG ANMP BAPN BJPD BKHP BKNO BPBS BRKD
BWCN CAC CIKR CTU DGZ GBPM GPNB HWHS IAGM JDHH
JKTP KAGA KENP KGBP KHUH KLGA KUSI LLTG MIKD MJNS
MKTL MNAP MNDK MSGR MTIP NDF NDNR NGJA NRMH NUGN
NXNR ODE PADI PERR PUNA PUPU RAC RBQ RHBH RTGR
RTS SBGB SIBR SIJU SJHG SKDG SMVJ SNCA SNMY SNTR
SRB SSKI SWLN TGBP TKX VEML WKND
```

</details>

The directory covers stations and halts from open data, including some inactive or planned locations. Sources can disagree on codes, locations and operational status. It is not an official complete list of operating passenger stations. See [credits and licences](public/data/credits.html). The merge uses [bharatlas](https://bharatlas.com/view/ir_stations), [Wikidata](https://www.wikidata.org/wiki/Property:P5696), [geoBoundaries](https://www.geoboundaries.org/) and the Karnataka extract below.

Run `python scripts/stations.py` from `web` with Python 3.10+ to generate both `public/data/stations.json` and `../backend/src/stations.json`. The script downloads missing inputs into ignored `.cache`. Use `--refresh` to re-download all three sources. The two local OSM inputs are versioned separately. `scripts/india-osm.json` contains 55 additional station or halt nodes from the 20 December 2026 OpenStreetMap extract, matched via `ref` during the passenger-list check. Keep their stable node IDs and review closure tags and coordinates before updating those records. `scripts/karnataka.json` holds the corridor extract. The merge normalizes names, filters unusable or non-station entries, combines nearby same-name records, preserves legacy code aliases, and keeps projected corridor stops. Review the diff and run the tests before releasing both files together. Redeploy Lambda when the code list changes. The app does not query external directories at runtime.

## Corridor and licensing

The corridor geometry, Karnataka track layer and `scripts/karnataka.json` are derived from [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) under [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). The extract date is in `stations.json`. The online basemap uses OpenFreeMap and OpenMapTiles.

| Station | Code | km from origin |
| --- | --- | ---: |
| Belagavi | BGM | 0 |
| Hubballi | UBL | 142 |
| KSR Bengaluru | SBC | 611 |

Use this same distance axis for both legs, including `interchange.distanceKm` and `positionKm`. These are measured distances for the selected demo alignment, not official railway chainage. The 85 nearby stations and halts describe geography. A service timetable may skip stations.

Run `node scripts/rail.mjs` to refresh from Overpass or `node scripts/rail.mjs path/to/overpass.json` to process a saved response. Then run `python scripts/stations.py` to include the refreshed extract in both directories. The script queries Karnataka railway ways without service tracks plus station and halt nodes. It deduplicates graph edges by node ID and routes via Hubballi on an undirected graph. At SBC it takes a connected platform approach via Yesvantpur. Turf projects stations within 350 m onto the line and computes cumulative distance. A fresh extract can change the alignment. Review the output, rerun tests, and coordinate any updated kilometres with the simulator.

## Train simulation

The local demo runs in mock mode. The clock starts at 08:00 IST at 30×. L1 Malaprabha runs Belagavi → Londa → Dharwad → Hubballi. L2 Tungabhadra continues from Hubballi via Haveri, Davanagere, Birur, Arsikere, Tumakuru and Yesvantpur to Bengaluru. Names, timetable, speeds and reports are illustrative. No live train feed is connected.

- Play, pause or reset with the bottom controls. Reset restores the forward timetable and pauses it. Select 1×, 10×, 30× or 60×. The skip button advances both trains to the scheduled connecting departure. The two arrows restart the journey in the other direction and keep each train on its own leg.
- Select a marker or L1/L2 to inspect its next stop, simulated ETA, current speed and delay. Follow centers the camera on it. Dragging the map or selecting a station ends follow mode.
- Set a speed limit between 30 and 130 km/h. Nominal cruise is 85 km/h. A late train can use the remaining speed allowance to recover time. Dwell is two minutes except for three at Davanagere. Additional delays extend a hold, with braking before a standstill.
- Freeze telemetry to retain the most recent position and timestamp. The estimator advances independently. To see a discrepancy, inject a delay while reports are frozen, play for a while, then resume telemetry. The display reconciles along the track.
- The simulator uses the contract's train IDs, interchange distance and planned transfer interval. It replays full legs from their origins independently of the static mid-trip fixture positions. Local demo controls never call the HTTP simulator endpoints. No risk score or alert is generated by the animation.

The motion model in `src/sim/motion.ts` integrates acceleration and braking in steps of up to 250 ms of simulated time. `simulation.ts` manages clock, report gaps and predictions. `track.ts` indexes the actual polyline by cumulative distance. MapLibre markers update from animation frames and the controls refresh up to five times per second.

## Journey planner and connection monitor

In **mock mode**, open **Journey** and select the stations served by the two simulated runs. The available pair is L1 and L2 via Hubballi. L1 can start at Belagavi, Londa or Dharwad. The destination may be any scheduled L2 stop beyond Hubballi. The simulation starts on the selected service date at the chosen time in IST. The **Corridor** tab keeps the full station list available.

Select **Start monitoring**. Orange and violet tracks show the two legs. Selecting a leg opens the same details as selecting its train on the map. Changing the rider profile while monitoring preserves the playback clock. Reset restarts the selected journey paused, with the current example and profile. Reverse playback pauses forward monitoring. **End monitoring** restores the full route.

| Rider profile | Walk | Buffer | Required |
| --- | ---: | ---: | ---: |
| Normal | 6 min | 4 min | 10 min |
| Luggage | 10 min | 5 min | 15 min |
| Step-free | 14 min | 6 min | 20 min |

These are illustrative journey-planning allowances. The current transfer window runs from the later of estimated arrival and the simulation clock until estimated departure. Margin subtracts the required time from this window and can be negative. Predictions carry the current simulated delay to the end of each leg. Report timestamps and positions follow the same clock as the markers. An estimated time marked +1 is on the next day.

**Risk example** reloads the original Clear, Amber or Red JSON fixture and restarts playback with its initial delay. The probability, classification and snapshot age come directly from that fixture. Profile choices and playback controls change the time available for the connection independently. The backend owns risk evaluation. The two later departures are offsets from L2 in the fixture. Their display names are illustrative, and the arrival estimates use the simulated L2 duration to the chosen destination.

## Fog Mode demo

Choose **Demo** in mock mode. This restarts playback on the approach to Hubballi. Select **Run automated demo** to run the sequence in real seconds while the simulation advances at 30×. Manual controls interrupt the script. Exit Demo to return to the selected journey.

| Seconds | Demo event |
| ---: | --- |
| 0 | Clear fixture, 8% |
| 10 | L1 reports freeze |
| 20 | The simulated track range continues expanding |
| 30 | Add 18 minutes of delay and load Amber, 42% |
| 45 | Add another 19 minutes and load Red, 87% |
| 55 | Show L3 and L4 departures and platforms |
| 65 | Resume reports and reconcile L1 along the track |

Select Hubballi's colored ring for the current P(miss). Use **Risk example** to choose an offline fixture. Manual delay changes affect motion only. Reports are flagged stale after five simulated minutes. During a freeze the solid blue dot marks the last simulated observation. The faded marker is an estimate. The shaded section extends along mapped track at the last reported speed limit, bounded by the end of that train's run. Width is illustrative and has no statistical confidence level. Offline examples send no SNS messages.

### Corridor distance reference
Indian Railways [Southern Zone timetable, 15 August 2018, PDF page 144](https://sr.indianrailways.gov.in/cris/uploads/files/1536216488446-South-Zone-Timetable-2018.pdf#page=144) lists Hubballi at 469 km and Belagavi at 611 km from KSR Bengaluru. The BGM-origin axis is 0 / 142 / 611 km. These are published whole-kilometre timetable figures, not a verified current 2026 timetable. OSM geometry length is separately retained as geometryKm; intermediate distances are interpolated estimates, not official station chainages.
