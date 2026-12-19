# Fog Mode backend
Shashidhar's workstream. The `/web` folder is intentionally untouched.
The contract example in `contract/trip-state.example.json` preserves the response shape; corridor values now use the published timetable reference.

## Setup (Windows Git Bash)
```bash
cd backend
py -3.12 -m venv .venv
source .venv/Scripts/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
sam validate
sam build --use-container
sam local start-api --port 3001
```
If Python 3.12 is absent, install it first. The mock endpoint `GET http://127.0.0.1:3001/trip-state/mock` requires no tables. All other endpoints need DynamoDB and SNS; unit/integration tests use moto rather than live AWS. No deployment is required for local tests.

## API contract
- POST /create-trip: JSON `{"leg1":{"train":"L1","scheduledArrivalEpoch":<seconds>},"leg2":{"train":"L2","scheduledDepartureEpoch":<seconds>,"platform":"3"},"interchangeId":"UBL","riderProfile":"normal"}`. Epochs are Unix seconds; create an arrival within 24h, then a departure within six hours.
- GET /trip-state/{tripId}: response matches the document. GET /trip-state/mock returns the corrected example even without AWS resources.
- POST /sim/delay: `{"tripId":"...","addMinutes":12}` (zero generates a fresh reading).
- POST /sim/freeze: `{"tripId":"...","freeze":true}`.
- POST /sim/reset: `{"tripId":"..."}`.
- Profiles: normal, luggage, step-free. Positions use BGM-relative timetable distances: 0, 142, 611 km. See web README for geometry calibration and source.
- Simulator only: no RailRadar calls or secret required. The synthetic next services are offsets from the chosen Leg 2 departure, not a real schedule.

## Deploy only after review
API uses AWS_IAM to avoid a publicly writable paid-account demo. The loopback signed proxy below supports a local AWS-connected demo; public web hosting still needs per-user authorization. Do not embed AWS credentials in the frontend. The demo script uses temporary SSO credentials in Bash. Scheduler is disabled by default; a once-per-minute tick processes only due trips (5 minutes far away, 1 minute within 25 minutes), then stops polling completed trips. This deliberately avoids per-trip scheduler resources for the small demo. DynamoDB on-demand, TTL and seven-day Lambda logs. Budgets are alerts, not caps.
```bash
aws sso login --profile project-admin
sam deploy --guided --profile project-admin
# choose stack fog-mode-dev, ap-south-1, SchedulerState=DISABLED initially
# approve IAM changes only after review, and set a consenting AlertEmail
aws lambda invoke --function-name <SeedFunctionName> --profile project-admin seed-result.json
# confirm SNS subscription in email; update stack SchedulerState=ENABLED when ready
export API_URL=<ApiUrl>
export AWS_PROFILE=project-admin
bash scripts/demo.sh
```
For a rehearsal, deploy with AlertCooldownSeconds=5 and run DEMO_COOLDOWN_SECONDS=6 bash scripts/demo.sh; default cooldown is 300 seconds. The script expects Amber then Red; inspect the responses and confirmed email. Unsubscribe/delete demo stack after use.

## Limitations before production
Synthetic, uncalibrated risk estimates and placeholder transfer data and estimated intermediate corridor distances; no live ETA guarantee. The standard SNS topic sends to all confirmed demo recipients (not individual trip users). State conditional writes suppress concurrent duplicates, cooldown queues alerts, but a process failure between reserving and publishing can lose an alert; SNS delivery is at least once. A durable outbox and recipient authorization are needed for production. The poller scans the small demo table and invokes evaluate synchronously, which is not appropriate for large workloads. No production deployment or real emails are implied by local tests. Never advise a traveler to run; check official station information.

## Signed AWS browser demo (local workstation)
Once deployed and seeded, start the Python proxy in the backend virtual environment:
```bash
aws sso login --profile project-admin
python scripts/cloud_proxy.py --api-url https://YOUR_API_ID.execute-api.ap-south-1.amazonaws.com/dev --profile project-admin
```
In a second terminal, from web, run npm run dev -- --mode cloud. Vite binds to loopback and forwards
only the agreed API routes to the proxy. AWS credentials never enter the browser.
This is a local operator demo, not a public hosted backend or multi-user authorization system.
