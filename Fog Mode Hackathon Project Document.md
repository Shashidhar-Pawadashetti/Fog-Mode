# Fog Mode: Hackathon Project Document

*Winter Hacks by WeMakeDevs (AWS track). Predictive rail connection alerts with a live railway map.*

## 1. Summary

Fog Mode helps a passenger on a two-train journey. The user enters both legs of the trip. If the first train runs late, Fog Mode warns them when the connection is at risk and tells them when risk falls. On the demo corridor, it also illustrates later-service options.

The hard part is deciding **when** to send the alert. Train updates are patchy, and the time to change platforms varies from person to person and station to station. Alert too early and the user stops trusting the app. Alert too late and the warning is useless.

Our solution has three parts:

1. A **risk engine** on AWS (EventBridge, Lambda, DynamoDB, SNS) that estimates the probability of missing the connection and alerts with hysteresis.
2. A **live map** (MapLibre) in the style of RailRadar that shows trains, tracks, stations, data freshness and the connection risk.
3. A **simulator** for rehearsals and an optional RailRadar adapter for live or hybrid trips.

**Demo pitch.** A delayed train is only half the story. A rider with luggage may need extra time to cross Hubballi, and an old report makes a tight connection harder to judge. Fog Mode shows when to prepare, when to switch and when risk recovers. Our end-to-end hackathon demo is **Belagavi (BGM) → Hubballi (UBL) → KSR Bengaluru (SBC)**. EventBridge schedules checks, Lambda estimates connection risk, DynamoDB stores the trip and SNS emails approved, confirmed riders on risk changes. This corridor uses mapped railway geometry and illustrative train reports, transfer times and later departures. Other simulated routes use nationwide station search, straight-line distance, a six-minute average walk and illustrative risk. They have no verified timetables or later services. The optional RailRadar adapter still needs field validation. With a usable inbound report, it flags an unreported onward departure as **assumed on schedule**. Cancellation or diversion stops the estimate. Live alternatives can include the following day. Confirm scheduled or unknown platforms at the station.

## 2. Problem Statement

**Challenge:** You are taking two trains home and your first train is running late. Enter both legs of the trip and get a heads-up if your connection is at risk, with the next service you could take.

**The hard part:** Deciding when to send an alert when train updates are patchy and the time it takes to change platforms varies.

**Required AWS technologies:** EventBridge, Lambda, DynamoDB, SNS.

### Why the problem is hard

| Source of uncertainty | What goes wrong |
| --- | --- |
| Stale or missing train updates | The reported delay may be minutes old, or absent when a train stalls |
| Delay drift | A delay of 16 minutes now may become 60 later, because delays are right-skewed |
| Variable transfer time | Platform distance, stairs, luggage, mobility needs and last-minute platform changes all change the walking time |
| Onward train may also be late | A late second train can rescue a tight connection that a single-leg check would call lost |
| Alert fatigue | Too many false alarms train users to ignore alerts (the cry-wolf effect) |

## 3. Why It Matters

The following points come from the team’s market research document and should be checked against their original sources before being presented as fact.

- Headline punctuality statistics measure trains, not passenger connections. A train a few minutes late can still count as “on time” while passengers miss transfers and wait 30 to 60 minutes.
- Research cited in the team document reports that average transfer survival falls from about 98% with long planned transfers (over 30 minutes) to about 80% with 10 minutes or less.
- On unprotected multi-operator tickets, a missed connection can raise the price of the replacement journey sharply, and some travelers need an unplanned overnight stay.
- India has a very large rail user base, and winter fog disrupts running times and cancels trains. Linear delay extrapolation can badly underestimate arrival time during fog.

## 4. Existing Solutions and Their Gaps

Existing tools tell passengers where a single train is. None of them models the connection between two trains. The Indian rows below come from the team’s research document (Fog\_Mode\_Project\_Specification.docx) and have not been independently verified.

### How the Indian rail data pipeline works today

| Layer | Data pipeline | How it tracks and predicts | Gap Fog Mode targets |
| --- | --- | --- | --- |
| Indian Railways COA + RTIS / REMMLOT (backend source) | The Control Office Application (COA) automates control rooms across all 68 divisions. It ingests Train Signal Register (TSR) station logs and locomotive GPS feeds via RTIS (30-second mid-section updates) and REMMLOT. | Automates charting and pushes live status downstream to NTES and FOIS/ICMS. | Built for railway operations and single-train dispatch, not passenger transfer risk. Mid-section updates can lag when GPS or control feeds drop. |
| NTES / RailOne (official passenger interface) | Downstream consumer of the COA and CAS feeds. | Shows scheduled versus actual or expected arrival and departure, platform numbers, and official exceptions (cancelled, diverted). | Single-train silo: the passenger looks up Leg 1 and Leg 2 separately and works out the transfer by hand. |
| Crowdsourced trackers (Where Is My Train, RailRadar) | Anonymized onboard mobile GPS and cell-tower triangulation shared by passengers, validated against mapped route geometry and running history. | Smooths positions between reports and updates more often than manual station logs. | Frozen position problem: when onboard coverage drops in fog or remote stretches, the status freezes on the last known delay until it suddenly jumps. No proactive transfer-risk state machine. |
| Third-party rail APIs (RailKit, RailRadar, APIclub) | Wrap NTES feeds or crowdsourced engines into REST endpoints (/live, /between, /exceptions). | Last reported positions are estimates; upstream reports may lag, so `lastUpdate` must be checked before showing a live badge. | Expose raw telemetry per train. Multi-leg connection logic, freshness penalties and alert deduplication are left to the developer. |

### Apps beyond India

| Category | Examples | Strengths | Gap for Fog Mode |
| --- | --- | --- | --- |
| General map apps | Google Maps, Apple Maps | Global routing, offline maps | Use static transfer times; no probabilistic connection-risk alerts |
| Operator apps | DB Navigator, SBB Mobile, NS App | Ticketing, push alerts | Limited to one operator; point-estimate forecasts |
| Ticketing / OTA apps | Trainline, Omio, Ixigo | Large user base, disruption nudges | Mostly reactive; tied to their own bookings |
| Urban multimodal apps | Transit, Citymapper, Moovit | Crowdsourced live data, good for frequent services | Built for short headways where a missed vehicle is low-stakes |
| Train trackers | Realtime Trains | Raw UK signalling data | Single-country; needs rail expertise to read; does not monitor two-leg connections |

### RailRadar (map inspiration)

RailRadar (railradar.in) presents a live railway map of India with these layers:

| Layer | What it displays |
| --- | --- |
| 1 | India map, cities, rivers and roads |
| 2 | Actual railway tracks |
| 3 | Railway stations and junctions |
| 4 | Moving train icons |
| 5 | Train details, speed, delays and route information |

As disclosed on the site (per our team’s research, to be verified): railway network from the RBS dataset and a custom geospatial model; live train location from passenger GPS; schedules from compiled timetables; delays from running information; ETAs from historical running patterns and current progress; and custom map-matching for track positioning.

RailRadar shows **where trains are**. Fog Mode adds **whether your connection will hold**, how sure we are, and what to do about it.

The weakness of crowdsourced trackers is the frozen position. When passenger coverage drops in fog or on remote stretches, the displayed delay stays at the last report and then jumps. Fog Mode treats a long silence as information: the older the last ping, the wider the uncertainty and the higher the connection risk.

## 5. Proposed Solution

### 5.1 User flow

1. The user enters Leg 1 (train, origin, interchange station, scheduled arrival) and Leg 2 (train, scheduled departure, platform) and their rider profile (normal, luggage, step-free).
2. The user can enter an operator-approved email address and confirm the SNS subscription to receive alerts. Other trips can still be created and monitored on screen.
3. The system monitors the trip, more often as the interchange approaches.
4. The system computes the probability of missing the connection and moves through three states: Clear, Amber, Red.
5. On escalation or de-escalation, the user gets an alert with the risk, data age and next services where available; a return to Clear sends a recovery notice.
6. The map shows the trains, the interchange risk ring and the uncertainty about each position.

### 5.2 Core idea: probability instead of a single delay number

Static rules compare one reported delay with one fixed minimum connection time. We model both sides as distributions:

- **Arrival delay of Leg 1** starts from the reported delay and adds right-skewed uncertainty that grows with data staleness and the number of stops remaining.
- **Transfer time** is a lognormal distribution per station and platform pair, scaled by rider profile, plus a chance of a last-minute platform change that adds 3 to 5 minutes.
- **Leg 2 departure** may itself be late, which can rescue a tight connection.

We estimate `P(miss) = P(arrival of Leg 1 + transfer time > departure of Leg 2)` using a small Monte Carlo simulation (about 2,000 samples) inside a Lambda function.

### 5.3 Alert timing: three states with hysteresis

| State | Meaning | Enter | Exit |
| --- | --- | --- | --- |
| Clear | No initial alert; recovery notice after a published warning | Default or risk recovers | Amber or Red entry conditions met |
| Amber (Watch & Prepare) | Risk is rising | P > 0.25 within 35 minutes of the interchange on two readings at least 60 seconds apart | P < 0.15 |
| Red (Switch now) | Connection likely lost | P > 0.60, or a certain miss on fresh data | P < 0.40 |

Rules that keep alerts trustworthy:

- Send an alert when the published state escalates or de-escalates, or when the recommended next service changes at a non-Clear severity.
- Only an escalation above the last published severity bypasses the five-minute cooldown. De-escalations and same-severity service changes wait for the first eligible evaluation; a queued recovery is discarded if no longer current. The map still updates immediately.
- The distribution widens as reports age. At five minutes, the map and alert text flag stale data.
- The table uses the normal profile. Luggage riders enter Amber above 22% and Red above 55%, then exit Red below 35%. Step-free riders use 20%, 50% and 30% respectively.
- Alerts never tell users to run. They name a calm action, such as moving toward the exit nearest the next platform.

The thresholds are starting values and should be tuned with the simulator.

### 5.4 Next-service recommendation

For Belagavi → Hubballi → Bengaluru only, the AWS demo creates synthetic departures at 35, 70 and 120 minutes after the rider’s chosen Leg 2 departure. It lists up to two that allow enough time for the walk after arrival, using the 80th percentile of walking time. Other station combinations expose an empty next-services list instead of inventing a timetable. Check official station information for actual departures and platforms.

### 5.5 Map experience (RailRadar-style layer)

- Dark and light basemap, zoom and pan, and station search.
- Karnataka railway tracks and stations, with the Belagavi to Hubballi to Bengaluru corridor highlighted.
- Animated trains with speed and direction, and simulated station stops.
- **Live versus estimated:** a solid icon for a recent GPS fix and a hollow icon for a model estimate.
- **Staleness cone:** a glowing section of track around each estimated position that grows as data ages and shrinks on a fresh update.
- **Risk ring** on the interchange station colored by state, with a side panel showing P(miss), data age, alert state and next services.

### 5.6 Scope

**In scope for the hackathon:** items 1 to 3 below plus missed-connection prediction.

| Area | Planned features | Hackathon priority |
| --- | --- | --- |
| 1. Interactive railway map | India map, Karnataka tracks and stations, zoom, pan, dark mode, station search | Must |
| 2. Train simulation | Belagavi to Hubballi to Bengaluru corridor, animated trains, speed and direction, station stops | Must |
| 3. Live tracking | Permitted railway APIs, real-time positions, delay calculation, next stations and ETA, live versus estimated | Stretch |
| 4. Independent tracking engine | Passenger GPS collection, map matching, bad-report detection, railway graph routing, India-wide expansion | Roadmap |
| 5. AI integration | Delay prediction, congestion detection, journey recommendations, historical punctuality, missed-connection prediction | Missed-connection prediction is core; the rest is roadmap |

## 6. Architecture

```
Web app (MapLibre) ──► API Gateway ──► Lambda: create-trip ──► DynamoDB (Trips)
                                                                  │
EventBridge Scheduler (every minute) ────────────────────────────┤
        │                                                         ▼
        ▼                                           DynamoDB (FeedCache, Stations, Timetable)
Lambda: poller ──► due trips ──► simulated reports ──► FeedCache
        │
        ▼
evaluate() ──► Monte Carlo P(miss) ──► state machine ──► next-service lookup
        │                                                              │
        └──────────────────────────────► SNS topic ──► filtered email

Web app ◄── API Gateway ◄── Lambda: trip-state (reads DynamoDB)
```

### Components

| Service | Role |
| --- | --- |
| EventBridge Scheduler | Runs the poller every minute. Each trip is due every five minutes when far away and every minute within 25 minutes of arrival. Polling stops after arrival on an unfrozen feed. |
| Lambda | create-trip, poller, evaluate, next-service lookup, trip-state API, feed simulator |
| DynamoDB | Trips, FeedCache (with TTL), Stations (transfer-time data), Timetable |
| SNS | Filters escalation, risk-decrease and recovery emails by trip ID for confirmed recipients |
| API Gateway | Trip creation and trip-state endpoints for the frontend |
| Vite and the loopback signing proxy | Serve the local demo and forward allowlisted API requests with AWS IAM authentication |
| CloudWatch | Logs and metrics for debugging and the demo |

### DynamoDB tables

- **Trips** stores both legs, rider profile, risk, alert history and the next poll time. The DueTrips index spreads active trips across eight logical keys and also drains the legacy key. The demo poller processes due work serially. SNS holds the raw recipient address; new confirmations require an approved email digest.
- **FeedCache:** train key, reported delay, source timestamp, source name, TTL.
- **Stations:** station id, minimum connection time, mean and spread of walking time per platform pair, platform-change probability.
- **Timetable:** route and departure time, platform.

## 7. Prerequisites

### Knowledge

**Must have**

- AWS serverless basics: Lambda events and IAM roles, EventBridge Scheduler, SNS topics and subscriptions.
- DynamoDB data modeling: partition and sort keys, get, query and update operations, TTL.
- Python (or Node.js) for Lambda, with `boto3`.
- REST APIs and JSON.
- Basic probability: normal and lognormal distributions, percentiles, Monte Carlo simulation.
- Rail data concepts: scheduled versus estimated times, platforms, minimum connection time, GTFS and GTFS-Realtime.

**Good to have**

- State machines and hysteresis.
- Infrastructure as code (SAM or CDK).
- Geospatial basics: GeoJSON, line geometry, coordinate systems, map matching.
- Notification design.

### Accounts and setup

- AWS account with a billing alert, and the AWS CLI configured.
- GitHub repository and an agreed folder structure.
- API key requests for any live rail data source (these can take days, so request early).
- A confirmed SNS channel. Email is the safest for the demo, and each recipient must confirm the subscription.

## 8. Tools and Technologies

| Area | Choice |
| --- | --- |
| Cloud | AWS: EventBridge, Lambda, DynamoDB, SNS, API Gateway, S3, CloudFront, CloudWatch, IAM |
| Infrastructure as code | AWS SAM (or CDK), with Docker for local testing |
| Backend language | Python 3.12 with `boto3` |
| Backend testing | `pytest` and `moto` |
| Frontend | React with Vite, Tailwind CSS, `recharts` for the risk chart |
| Map | MapLibre GL JS, with an open dark basemap style |
| Geospatial | Turf.js for distance along a line, bearing and slicing; OpenStreetMap rail data via Overpass; optional mapshaper or tippecanoe for simplifying data |
| Station search | Fuse.js (client-side) |
| Version control and CI | Git, GitHub, optional GitHub Actions |
| API testing | Postman or curl |

### Data sources

| Need | Option |
| --- | --- |
| Track and station geometry | OpenStreetMap (`railway=rail`, `railway=station`, `railway=halt`) for Karnataka via Overpass. Keep the OSM attribution. If a licensed dataset such as the one RailRadar discloses is available to the team, evaluate it separately and respect its license. |
| Static timetables | Published timetables or GTFS feeds where available; otherwise a small hand-built seed for the demo route |
| Live train status | Use only sources whose terms permit it. Do not scrape other apps. The simulator is the primary demo source. |
| Transfer times | Hand-entered for two or three demo stations, later learned from anonymized traces |
| Fallback | Our own feed simulator that produces delays, gaps and stale updates on command |

## 9. Build Plan

### Phase 0: Setup

- Create the AWS account, billing alerts and CLI profile.
- Install SAM CLI, Docker, Python and Node.
- Create the repo and divide roles: infrastructure and Lambdas, risk model and simulator, frontend and map.
- Request live-data keys.

### Phase 1: Map foundation

- Pull Karnataka rail lines and stations from OpenStreetMap.
- Clean the data (remove sidings and yards, repair broken or duplicate ways).
- Stitch the Belagavi to Hubballi to Bengaluru ways into one ordered corridor line and compute each station’s distance along it.
- Build the MapLibre app with tracks, stations, station search, zoom, pan and dark mode.

### Phase 2: Simulation

- Define a schedule for two or three trains on the corridor, with dwell times.
- Animate trains along the corridor with speed and bearing.
- Add a delay-injector control and an option to make updates patchy.

### Phase 3: Backend

- Create the DynamoDB tables and seed stations and timetable.
- Build the create-trip Lambda and API.
- Build the poller (reading from the simulator), then the evaluate Lambda with the Monte Carlo, state machine and next-service lookup.
- Wire EventBridge Scheduler and SNS.

### Phase 4: Integration

- Add the trip-state API and connect the map: risk ring, side panel, live-versus-estimated icons, staleness cone and alert banner.
- Make sure the map and the SNS alert move on the same state change.

### Phase 5: Tuning and demo

- Replay scenarios and tune thresholds to reduce false alarms without missing real misses.
- Record a backup demo video.
- Prepare the pitch and slides.

### Phase 6: Stretch goals

- Integrate a permitted live data feed and label live versus estimated positions.
- WebSocket push instead of polling.
- Historical punctuality view and delay-prediction model.
- Passenger GPS collection and map matching (roadmap).

### Suggested team roles

| Role | Responsibilities |
| --- | --- |
| Infrastructure and backend | SAM template, Lambdas, DynamoDB, SNS, EventBridge |
| Risk model and data | Monte Carlo, thresholds, simulator, station data, tests |
| Frontend and map | MapLibre app, corridor data, animations, dashboard |
| Product and demo | Pitch, scenarios, documentation, testing |

### Work split for two members

Member A owns the cloud and the risk engine. Member B owns the map and the user experience. Both build against one shared data contract, so neither waits for the other.

| Block | Member A: cloud and risk engine | Member B: map and experience | Sync point |
| --- | --- | --- | --- |
| 0. Together (about 1 hour) | Agree the data contract below, create the repo, AWS account, billing alert, SAM skeleton | Same; request any live-data keys; pick the basemap style | Contract committed to the repo |
| 1. Foundations | DynamoDB tables (Trips, FeedCache, Stations, Timetable) with seed data; create-trip Lambda; trip-state API returning a **mock** response | Pull Karnataka OSM data; script that stitches the Belagavi to Hubballi to Bengaluru corridor and computes station distances; MapLibre app with tracks, stations, station search, dark mode | A’s mock API is reachable from B’s app |
| 2. Core logic | Simulator Lambda (delay, freeze, reset); poller; evaluate Lambda with Monte Carlo, Clear/Amber/Red state machine, next-service lookup; EventBridge schedule; SNS topic | Train animation along the corridor with speed, bearing and station stops; trip entry form; side panel (risk, data age, next services); risk ring and staleness cone driven by the mock response | Both sides match the contract; B runs on mock data, A runs on the simulator |
| 3. Integration | Replace mock with real trip-state output; tune thresholds with replayed scenarios; unit tests with moto; CloudWatch logs | Swap mock for the real API; show alert banner on state change; live versus estimated icons | End-to-end run of the demo script |
| 4. Together | Fix defects; confirm one alert per state change | Polish the UI; record a backup demo video | Rehearse the demo twice |

**Shared data contract (agree in Block 0).** Positions are given as kilometres along the corridor line, so the frontend can place a train with Turf.js without needing coordinates from the backend.

```json
{
  "tripId": "mock",
  "state": "AMBER",
  "pMiss": 0.42,
  "dataAgeMin": 6,
  "dataStale": true,
  "mode": "simulated",
  "interchange": { "station": "Hubballi", "distanceKm": 142 },
  "leg1": { "train": "L1", "delayMin": 18, "etaEpoch": 1766200000,
    "lastReportEpoch": 1766199000, "positionKm": 76.4, "positionIsLive": false },
  "leg2": { "train": "L2", "depEpoch": 1766201500, "platform": "3", "positionKm": 142 },
  "nextServices": [ { "train": "L3", "depEpoch": 1766203600, "platform": "2" } ]
}
```

Simulator endpoints used by the demo console: `POST /sim/delay` (tripId, addMinutes), `POST /sim/freeze` (tripId, freeze), `POST /sim/reset` (tripId). Train numbers and epochs above are placeholders.

**Working rules.**

- Work on separate folders (`/backend` for A, `/web` for B) so merges stay clean.
- Any change to the contract is agreed by both before it is committed.
- B never waits for A: mock JSON files covering Clear, Amber and Red states live in `/web/mocks`.
- A never waits for B: curl or Postman scripts in `/backend/scripts` exercise every endpoint.
- Short sync at the end of each block; integration starts only when both sides pass their own checks.

## 10. Demo Plan

1. Show the AWS badge with `FeedMode=simulated`. Rehearse without a provider key. Local synthetic replay uses invented trains 90001, 90002 and 90003. Live and hybrid require a RailRadar key in SSM and spend quota.
2. Use Belagavi (BGM) → Hubballi (UBL) → KSR Bengaluru (SBC), normal profile, arrival in 10 minutes and a 20-minute transfer. Preapprove the demo email and confirm SNS ahead of the demo. Allow time for subscription filters to propagate.
3. Reset to restart the clock. Add 12 minutes once. The first reading stays Clear. A scheduled reading at least a minute later confirms Amber.
4. Show the Amazon SNS email with the estimated risk, report age and suggested departures.
5. Add 15 more minutes. Show the immediate Red escalation and explain that L3, L4 and L5 are synthetic offsets from the chosen departure.
6. Click **Recover 27 min** to remove the simulated delay. Show the lower-risk state immediately (if it crosses its exit threshold), without resetting alert history. Explain that recovery email waits five minutes after the last published alert and the next eligible evaluation, so noisy feeds cannot repeatedly announce recovery.
7. In a separate run, reset and freeze reports. Show the growing illustrative cone, the five-minute stale warning and the changing risk even with zero reported delay.
8. Briefly show nationwide station search. Explain that other routes use straight-line distance, a generic six-minute average walk and illustrative risk only; no actual later trains are offered.

## 11. Risks and Mitigations

| Risk | Mitigation |
| --- | --- |
| No permitted live Indian train API | Simulator as the primary demo source; treat live feed as a stretch goal |
| Dirty OpenStreetMap track data | Reserve time for cleaning; script the stitching; use a single corridor |
| Thresholds produce too many or too few alerts | Tune with replayed scenarios; use hysteresis, streaks and cooldowns |
| Scope too large | Prioritize map, simulation and missed-connection prediction; keep tracking engine and AI as roadmap |
| Email confirmation abuse or delay | IAM-gated, throttled API; allowlist new confirmation recipients by SHA-256 digest, accept pending trips and reconcile after confirmation |
| AWS cost and scale from frequent polling | Adaptive schedule, eight due-trip shards, billing alerts and short TTLs; serial demo poller requires further load testing |
| Safety and liability | Show probability and data age, avoid false certainty, never tell users to run |
| Data licensing | Respect OSM attribution and any feed terms; do not scrape other apps |

## 12. Roadmap After the Hackathon

- Passenger GPS collection, map matching and detection of bad reports.
- A railway graph for routing and coverage across India.
- Learned transfer times from anonymized traces for more stations.
- Delay prediction, congestion detection, historical punctuality analysis and journey recommendations.
- Partnerships with ticketing apps and operators for embedded alerts.

## 13. Success Criteria

- A working end-to-end corridor flow: trip entered, risk monitored, warnings and recovery delivered, illustrative next services shown.
- Uses EventBridge, Lambda, DynamoDB and SNS in a meaningful way.
- Map clearly shows trains, uncertainty and risk.
- Few false alarms and no missed Red events in tested scenarios.
- A clear, honest explanation of how the system handles patchy updates and variable transfer times.
