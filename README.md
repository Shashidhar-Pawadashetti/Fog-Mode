# Fog Mode

**Predictive rail connection alerts with a live railway map.**

Fog Mode monitors a two-train journey and warns passengers when a missed connection is likely — accounting for patchy or frozen train updates, right-skewed delay drift, and rider-specific platform transfer times. Built for **Winter Hacks by WeMakeDevs (AWS track)**.

> **Important:** Train telemetry, positions, and later replacement departures (`L3`–`L5`) are **simulated**. Risk probabilities and walking times are illustrative, not calibrated operational forecasts. Confirm actual schedules and platforms with official railway announcements.

| Amber — Uncertain connection (42%) | Red — Likely miss (87%) |
| :---: | :---: |
| ![Fog Mode Amber state on the Belagavi to Bengaluru corridor](web/screenshots/phase4-amber.png) | ![Fog Mode Red state on the Belagavi to Bengaluru corridor](web/screenshots/phase4-red.png) |

---

## Why Fog Mode?

Most rail apps track **one train at a time**. They leave passengers to calculate transfer risk manually — which breaks down when:

- **Updates freeze or stall** in fog or low-coverage stretches, making an old delay look current.
- **Delays drift right-skewed** — a 16-minute delay can widen sharply before the interchange.
- **Transfer times vary** by station, stairs, luggage, mobility needs, and last-minute platform changes.
- **Onward trains also run late**, which can rescue a tight connection.
- **Noisy alerts erode trust** (alert fatigue / cry-wolf effect).

Fog Mode treats missing time as uncertainty, estimates miss probability as a distribution rather than a single number, and escalates calmly with hysteresis.

---

## Features

- **Probabilistic risk engine** — Runs a 2,000-sample Monte Carlo simulation in AWS Lambda (`P(Leg 1 arrival + transfer > Leg 2 departure)`), modeling right-skewed delay drift, lognormal walking time, platform-change probability, and data staleness.
- **Three-state alert hysteresis** — `CLEAR`, `AMBER` (requires two readings ≥ 60s apart within 35 minutes of arrival), and `RED` (can escalate immediately), with a 300-second cooldown for recoveries and same-severity updates. Only escalation above the last published severity bypasses it.
- **Rider profiles** — Tailored walking-time multipliers and risk thresholds for `normal`, `luggage`, and `step-free` travelers.
- **AWS-native backend** — EventBridge Scheduler, Lambda, DynamoDB, API Gateway (`AWS_IAM`), and SNS email alerts filtered per `tripId`.
- **Interactive MapLibre map** — Dark/light basemap (OpenFreeMap), Karnataka track geometry, animated Belagavi → Hubballi → Bengaluru (`BGM` → `UBL` → `SBC`) corridor simulation, live vs. estimated markers, staleness uncertainty cone, and interchange risk ring.
- **India station directory** — Bundled offline snapshot of **9,831** distinct station codes across 32 states and union territories with fuzzy search via Fuse.js. Create simulated two-leg trips between any three distinct stations in India in `cloud` and `integration` modes.
- **Multiple data modes** — Run fully offline with `mock` fixtures, rehearse against real handlers via Moto in `integration` mode, or connect to the deployed AWS stack in `cloud` mode.

---

## Architecture

```mermaid
flowchart LR
  Web["Web App\n(React + MapLibre)"] --> Proxy["Loopback Signing Proxy\n(cloud_proxy.py, :3002)"]
  Proxy -->|AWS_IAM| APIGW["API Gateway"]
  APIGW --> Create["Lambda: create-trip"]
  APIGW --> State["Lambda: trip-state"]
  APIGW --> Sim["Lambda: simulator"]
  Sim --> Eval["Lambda: evaluate"]
  EB["EventBridge Scheduler\n(every 1 min)"] --> Poller["Lambda: poller"]
  Create --> DDB[("DynamoDB\nTrips · FeedCache\nStations · Timetable")]
  State --> DDB
  Sim --> DDB
  Poller --> DDB
  Eval --> DDB
  Poller --> SNS["Amazon SNS\n(tripId-filtered email)"]
  Eval --> SNS
```

### AWS Stack (`backend/template.yaml`)

| Service | Role |
| --- | --- |
| **EventBridge Scheduler** | Triggers `poller` every minute (`rate(1 minute)`). Each trip is due every 5 minutes when far away and every 1 minute within 25 minutes of arrival. |
| **AWS Lambda (Python 3.12)** | `create-trip`, `trip-state`, `simulator`, `poller`, `evaluate`, and `seed` handlers. |
| **Amazon DynamoDB** | `Trips` (with `DueTrips` GSI sharded across `simulated#0`–`simulated#7`), `FeedCache` (with TTL & poller lease lock), `Stations`, and `Timetable`. On-demand billing. |
| **Amazon API Gateway** | REST API authenticated with `AWS_IAM`, throttled at 5 req/s (burst 10). |
| **Amazon SNS** | Email alerts filtered by `tripId` message attribute. Optional `AlertEmailHashes` allowlist parameter controls who can subscribe. |
| **CloudWatch Logs** | 7-day log retention for all Lambda functions. |

---

For the demo deployment, rehearsals and fallback, see [Cloud rehearsal checklist](docs/DEMO_REHEARSAL.md).

## Risk Model & Alert States

Implemented in [`backend/src/risk.py`](backend/src/risk.py):

- **Inbound delay drift:** Gamma distribution widening with report age and remaining stops, plus Gaussian noise.
- **Transfer time:** Lognormal distribution per station scaled by rider profile, plus a chance of a 3–5 minute platform change.
- **Replacement services:** On the `BGM` → `UBL` → `SBC` demo corridor, synthetic services (`L3`, `L4`, `L5` at +35, +70, +120 min) are checked against the 80th percentile of walking time (`walking_p80`). Other Indian station pairs have empty `nextServices`.
- **Stale flag:** Reports are marked `dataStale: true` at **5 minutes (300 seconds)** of age.

| Profile | Walk Multiplier | Amber Entry (2 readings, ≥60s apart) | Amber Exit | Red Entry (immediate) | Red Exit |
| --- | ---: | ---: | ---: | ---: | ---: |
| `normal` | 1.00× | `pMiss > 0.25` | `pMiss < 0.15` | `pMiss > 0.60` | `pMiss < 0.40` |
| `luggage` | 1.30× | `pMiss > 0.22` | `pMiss < 0.15` | `pMiss > 0.55` | `pMiss < 0.35` |
| `step-free` | 1.65× | `pMiss > 0.20` | `pMiss < 0.15` | `pMiss > 0.50` | `pMiss < 0.30` |

*Escalating above the last published severity bypasses the 300-second cooldown. Recovery and same-severity service changes wait for the first eligible evaluation after cooldown; obsolete queued recoveries are discarded. The UI reflects the current risk without waiting for email.*

---

## Quick Start

### Prerequisites

- **Node.js 22.12+** and npm (frontend)
- **Python 3.12+** (backend, tests, signing proxy)
- **AWS SAM CLI** + AWS account (only for cloud deployment)
- A WebGL 2–capable browser (Chrome recommended for browser checks)

> Rehearse with SAM `FeedMode=simulated` or [local synthetic replay](backend/README.md#offline-replay-windows-powershell). Both work without a provider key. Replay uses invented trains 90001–90003. Live and hybrid require a RailRadar SSM SecureString and consume quota. SAM sets the Lambda variables shown in [`.env.example`](.env.example) from stack parameters. It does not read the root `.env` file.
>
> With a usable inbound report, an unstarted or unreported onward train uses its scheduled departure, visibly labelled **Assumed on schedule**. A cancellation or diversion blocks the risk estimate. Live alternatives can include the next day. Check the displayed date and confirm scheduled platforms at the station. See [feed configuration and quotas](backend/README.md#optional-railradar-configuration).

### Option 1: Offline Mock Demo (No AWS Required)

Run the interactive map, journey planner, and 65-second automated Fog Mode demo using local fixtures:

```bash
cd web
npm ci
npm run dev -- --mode mock
```

Open the printed local URL (typically `http://localhost:5173/`), select **Demo**, and click **Run automated demo** to watch Clear → Frozen telemetry → Amber (42%) → Red (87%) → Later services → Reconcile.

Append `?tracksOnly` to the URL to disable external basemap tile requests.

### Option 2: Local Backend Rehearsal (Real Handlers + Moto)

Exercise the actual Lambda handlers, Monte Carlo engine, and state machine locally without deploying to AWS or sending emails:

```bash
# Terminal 1: Backend virtual environment & local API (:3001)
cd backend
python -m venv .venv
source .venv/Scripts/activate   # Windows Git Bash (or .venv/bin/activate on macOS/Linux)
python -m pip install -r requirements-dev.txt
cd ../web
python scripts/local_api.py
```

```bash
# Terminal 2: Web app proxying /api -> :3001 (:5174)
cd web
npm ci
npm run dev -- --mode integration
```

Open `http://127.0.0.1:5174/`. Try creating the default trip, clicking **+12 min**, waiting/clicking **New reading** (Amber), and then **+15 min** (immediate Red).

### Option 3: Deployed AWS Demo (`cloud` mode)

1. **Validate, build, deploy, and seed** from `backend/`:

   ```bash
   cd backend
   sam validate --lint --region ap-south-1
   sam build
   sam deploy --stack-name fog-mode-dev --region ap-south-1 \
     --profile "$DEPLOY_PROFILE" --resolve-s3 --capabilities CAPABILITY_IAM \
     --parameter-overrides SchedulerState=ENABLED FeedMode=simulated DemoOperatorArn="$DEMO_OPERATOR_ARN" \
     --no-fail-on-empty-changeset
   ```

   Seed the `Stations` and `Timetable` tables by invoking `SeedFunctionName` from the stack outputs. To enable new SNS email subscriptions, pass comma-separated SHA-256 hashes of approved lowercase addresses via `AlertEmailHashes`.

2. **Start the loopback IAM signing proxy** (forwards allowlisted API calls on `:3002`):

   ```bash
   cd backend
   export AWS_PROFILE=fog-demo
   python scripts/cloud_proxy.py --api-url "$API_URL"
   ```

3. **Start the web app** (defaults to `cloud` mode on `http://127.0.0.1:5174/`):

   ```bash
   cd web
   npm ci
   npm run dev
   ```

Full deployment, SSO role setup, terminal demo (`scripts/demo.sh`), and cleanup steps live in [`backend/README.md`](backend/README.md) and [`web/README.md`](web/README.md).

---

## API Overview

| Method & Path | Purpose |
| --- | --- |
| `POST /create-trip` | Create a trip with both legs (Unix seconds), `originId`/`interchangeId`/`destinationId` (defaults: `BGM`/`UBL`/`SBC`), `riderProfile`, and optional `email`. |
| `GET /trip-state/{tripId}` | Fetch the current snapshot (`state`, `pMiss`, `dataAgeMin`, `dataStale`, leg positions, `nextServices`). Reading does not advance simulation. |
| `POST /sim/delay` | Adjust delay (`tripId`, `addMinutes` in `[-120, 120]`). Passing `0` triggers a fresh evaluation. |
| `POST /sim/freeze` | Freeze or resume telemetry (`tripId`, `freeze: true \| false`). |
| `POST /sim/reset` | Replay original arrival/departure offsets from now and clear delays, streaks, and alert history. |

See [`backend/contract/trip-state.example.json`](backend/contract/trip-state.example.json) for a full sample response.

---

## Testing & CI Checks

GitHub Actions workflows run backend and frontend checks automatically (see [`.github/workflows/backend.yml`](.github/workflows/backend.yml) and [`.github/workflows/web.yml`](.github/workflows/web.yml)).

**Backend:**

```bash
cd backend
python -m pytest -q
sam validate --lint --region ap-south-1
sam build
```

**Web:**

```bash
cd web
npm test
npm run build
npm run build -- --mode mock
```

**Optional Playwright browser checks** (Chrome required, run sequentially):

```bash
cd web
node scripts/cloud.mjs
node scripts/browser.mjs --preview
node scripts/journey.mjs --preview
node scripts/fog.mjs --preview
```

Demo recordings are available in [`web/recordings/Fog-Mode-Backup.mp4`](web/recordings/Fog-Mode-Backup.mp4) and [`web/recordings/Fog-Mode-API.mp4`](web/recordings/Fog-Mode-API.mp4).

---

## Repository Structure

```text
.
├── backend/
│   ├── contract/            # Shared trip-state JSON contract example
│   ├── scripts/             # cloud_proxy.py, demo.sh, demo.py, package_source.py
│   ├── src/
│   │   ├── app.py           # Lambda handlers (API, poller, evaluate, seed)
│   │   ├── risk.py          # Monte Carlo risk model & hysteresis state machine
│   │   ├── seed_data.py     # BGM–UBL–SBC demo station & timetable seeds
│   │   └── stations.json    # Bundled station lookup for Lambda validation
│   ├── tests/               # pytest + moto test suite
│   ├── template.yaml        # AWS SAM template
│   └── README.md            # Detailed backend & AWS deployment guide
├── web/
│   ├── mocks/               # Offline clear / amber / red JSON fixtures
│   ├── public/data/         # Corridor GeoJSON, tracks, stations.json, credits.html
│   ├── recordings/          # Backup & local API demo videos
│   ├── screenshots/         # UI screenshots
│   ├── scripts/             # Data refresh, local Moto API, and Playwright checks
│   ├── src/
│   │   ├── api/             # Contract validation, polling, trip creation
│   │   ├── journey/         # Planner, connection panel, risk history chart
│   │   ├── sim/             # Corridor motion model, telemetry & fog demo
│   │   ├── RailMap.tsx      # MapLibre GL map component
│   │   └── StationSearch.tsx
│   ├── package.json
│   └── README.md            # Detailed frontend, data & simulation guide
├── .github/workflows/       # CI pipelines for backend and web
├── .env.example             # Feed settings and RailRadar budget examples
└── Fog Mode Hackathon Project Document.md
```

---

## Limitations & Data Attribution

- **Simulated data only:** All positions, delays, staleness events, and replacement trains are simulated; no live rail feed is connected.
- **Single-operator local proxy:** `cloud_proxy.py` is intended for one trusted local operator. Public multi-user deployments require proper per-user auth.
- **Demo-scale polling & delivery:** SNS email delivery is at-least-once and filter updates can take up to 15 minutes (AWS documentation). An abrupt crash between a conditional write and SNS publish would require a durable outbox for guaranteed recovery.
- **Station directory:** Derived from open datasets — not an official complete list of currently operating Indian Railways stations. See [`web/public/data/credits.html`](web/public/data/credits.html) for full attribution:
  - Track/corridor geometry and supplemental station nodes: © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) (ODbL 1.0)
  - Basemap & fonts: [OpenFreeMap](https://openfreemap.org/) / OpenMapTiles
  - Station directory sources: [bharatlas](https://bharatlas.com/view/ir_stations) (CC BY 4.0), [Wikidata](https://www.wikidata.org/wiki/Property:P5696) (CC0), [geoBoundaries](https://www.geoboundaries.org/) / DataMeet India (CC BY 2.5 IN)
  - Reference corridor distances (BGM 0 / UBL 142 / SBC 611 km): Indian Railways Southern Zone timetable (August 2018)

## Tech Stack

- **Cloud & Backend:** AWS (EventBridge Scheduler, Lambda, DynamoDB, SNS, API Gateway, CloudWatch, IAM), AWS SAM, Python 3.12, `boto3`, `pytest`, `moto`
- **Frontend & Map:** React 19, TypeScript, Vite 7, Tailwind CSS 4, MapLibre GL JS 5, Turf.js, Fuse.js, Recharts, Zustand, Zod, Vitest, Playwright
