# Fog Mode backend

Fog Mode estimates connection risk at a selected Indian railway interchange with **simulated reports**. The end-to-end demo is **Belagavi (BGM) → Hubballi (UBL) → KSR Bengaluru (SBC)**. The AWS demo uses EventBridge Scheduler, Lambda, DynamoDB and SNS. Only this exact corridor has mapped track, seeded station transfer data and synthetic later services L3, L4 and L5 at +35, +70 and +120 minutes from the rider's planned L2 departure. The probabilities, walking times and intermediate stop distances are illustrative, not calibrated forecasts. Confirm actual travel options with station staff or official announcements.

Read the [release checklist](../README.md#release-checklist-for-operators) before configuring an environment. Use simulated mode for AWS rehearsals. Simulated trips and local synthetic replay need no provider key. Live and hybrid trips both require a RailRadar key in SSM. The SAM parameter `FeedMode` sets Lambda's `FEED_MODE`. SAM does not load the root `.env` file.

## Local checks

Run from the repository root in Windows Git Bash with Python 3.12 and the AWS SAM CLI.

```bash
cd backend
py -3.12 -m venv .venv
source .venv/Scripts/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
sam validate --lint --region ap-south-1
sam build
```

The [backend workflow](../.github/workflows/backend.yml) runs pytest, SAM lint and SAM build. Moto tests use local AWS substitutes and send no email. For a browser rehearsal, see the [web instructions](../web/README.md). The loopback Moto adapter supplies the explicit test principal `local-demo`. The authenticated `GET /trip-state/mock` endpoint serves the [contract example](contract/trip-state.example.json) without accessing tables.

## Trip contract

`POST /create-trip` accepts both legs in Unix seconds, an optional `email` when explicitly enabled and the profile `normal`, `luggage` or `step-free`. Choose an arrival in the next 24 hours and a departure within six hours after that. Example request using a clock called `now` in seconds

```js
{
  leg1: {train: "L1", scheduledArrivalEpoch: now + 600},
  leg2: {train: "L2", scheduledDepartureEpoch: now + 1800, platform: "3"},
  originId: "BGM", interchangeId: "UBL", destinationId: "SBC",
  riderProfile: "normal"
}
```

Send a JSON object of at most 16 KiB. Train and platform labels must be printable, nonblank strings up to 20 and 10 characters respectively. Times and delay changes accept whole numbers or decimal integer strings. The result includes `riderProfile` on newly generated snapshots. Older snapshots and the static mock can omit it.

Trip creation stores a private `ownerId` from the gateway request context. The handler checks the authorizer subject, authorizer principal ID, IAM caller ARN and gateway identity user in that order. The optional trusted proxy configuration still requires the configured signer and its validated subject. Request bodies, Basic Auth credentials and arbitrary client headers cannot set ownership. The external Basic Auth layer is unchanged. A shared gateway principal means shared access. A different IAM session ARN can also change the effective owner. Verify the identity supplied by the live integration before any rollout.

Planner, create, read and simulator requests require identity (401 if missing). Reads and all three simulator actions return 403 for another owner or a legacy trip without an owner. Create a new trip for those legacy records. The application never claims a trip on first access. Missing and expired trips return 404. In local tests use `as_user(request, "test-rider")` to supply a synthetic `requestContext.authorizer.principalId`.

Invalid input returns 400. Concurrent writes can return 409. Dependency failures return 503. Read the latest state before repeating any write, especially an additive delay. Trips expire two hours after scheduled departure. After expiry, readers and simulator commands reject the trip even while [DynamoDB TTL cleanup is pending](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/ttl-expired-items.html).

The three station fields default to BGM, UBL and SBC for existing clients. Use three distinct uppercase codes from the [station directory](../web/README.md#india-station-directory). For example, NDLS → HWH → MAS simulates a transfer at Howrah. Unknown or repeated codes return HTTP 400. The response includes all three fields in `route` and retains them on reset.

Lambda loads the compact `src/stations.json` lookup once per execution environment. Only the original corridor uses the three DynamoDB station seeds and synthetic timetable. Other connections assume one inbound call, an illustrative six-minute average transfer with two-minute spread and a 15% platform-change probability. Distance and progress use the great-circle separation of the first two stations. There is no verified track, train availability or timetable for these trips, so `nextServices` is empty.

| Operation | Effect |
| --- | --- |
| `GET /trip-state/{tripId}` | Returns the snapshot with age and `dataStale`. Reading a snapshot does not advance the simulation. |
| `POST /sim/delay` | Send `tripId` and `addMinutes` between -120 and 120. Zero requests another evaluation. |
| `POST /sim/freeze` | Send `tripId` and a boolean `freeze`. The last report ages until resumed. |
| `POST /sim/reset` | Send `tripId`. Replays the original arrival and departure offsets from now, renews expiration and clears delays, streaks and alert history, even after arrival and before expiry. |

Amber requires two qualifying observations at least 60 seconds apart. Only escalation above the last published severity bypasses the 300-second cooldown. A Red → Amber risk-decrease or return-to-Clear recovery notice waits until the first eligible evaluation at least 300 seconds after the last publish, if it is still current. Obsolete pending recoveries are discarded if risk rises again, and changes in recommended services at the same non-Clear severity also wait. The displayed risk updates immediately. Reset intentionally clears alert history; use a negative delay or the Recover button, not Reset, to demonstrate recovery. A report becomes stale at five minutes. The model increases uncertainty as the report ages and counts remaining simulated stops from the last position. Red exit probabilities are 40% for normal, 35% for luggage and 30% for step-free.

## Deploy and seed

Use your deployment profile in place of `fog-deploy` and set `DEMO_OPERATOR_ARN` to the IAM role ARN for the trusted SSO operator. These commands create AWS resources and start scheduled work. Run in `backend` after building.

```bash
export AWS_DEFAULT_REGION=ap-south-1
export DEPLOY_PROFILE=fog-deploy
aws sso login --profile "$DEPLOY_PROFILE"
: "${DEMO_OPERATOR_ARN:?Set the trusted IAM role ARN}"
# Optional: approve a new demo recipient without writing the raw address in this file.
# export ALERT_EMAIL_HASHES="$(python -c 'import getpass, hashlib; print(hashlib.sha256(getpass.getpass("Approved demo email: ").strip().lower().encode("utf-8")).hexdigest())')"
# For several recipients, set ALERT_EMAIL_HASHES to comma-separated SHA-256 digests.
# Preserve the full approved list on updates; empty disables NEW confirmations.
sam deploy --stack-name fog-mode-dev --region "$AWS_DEFAULT_REGION" \
  --profile "$DEPLOY_PROFILE" --resolve-s3 --capabilities CAPABILITY_IAM \
  --parameter-overrides SchedulerState=ENABLED FeedMode=simulated DemoOperatorArn="$DEMO_OPERATOR_ARN" \
    AlertEmailHashes="${ALERT_EMAIL_HASHES:-}" \
  --no-fail-on-empty-changeset
stack_output() {
  aws cloudformation describe-stacks --stack-name fog-mode-dev --region "$AWS_DEFAULT_REGION" \
    --profile "$DEPLOY_PROFILE" --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue | [0]" --output text
}
aws lambda invoke --profile "$DEPLOY_PROFILE" --function-name "$(stack_output SeedFunctionName)" .aws-sam/seed-result.json
cat .aws-sam/seed-result.json
export API_URL="$(stack_output ApiUrl)"
```

Check that seeding returned three stations and four services. The schedule defaults to enabled and ticks every minute. The poller queries eight `simulated#0`–`simulated#7` logical partitions of the `DueTrips` index (plus the legacy `simulated` key, whose active trips migrate as they are updated). It rotates the first shard each minute, paginates due items, checks their latest versions and evaluates them in-process. A trip is due every five minutes when far away and every minute within 25 minutes of arrival. Completed and expired trips leave the index. The poller runs at most once concurrently. Tables use on-demand billing, trip and feed items have TTLs, and Lambda logs have seven-day retention.

The poller takes a conditional 45-second lease in FeedCache. A normal exit releases it immediately. It also recovers from a 30-second Lambda timeout before the next tick. The lease works on low-quota accounts. Where [Lambda reservations are available](https://docs.aws.amazon.com/lambda/latest/dg/configuration-concurrency.html), set `ReservePollerConcurrency=true` to reserve one Lambda slot as well.

## Signed demo

The stack's optional `DemoRole` grants only `execute-api:Invoke` for the six API routes on this stage. Configure a new `fog-demo` profile to assume this role from the SSO operator's profile. The proxy and script use `fog-demo` by default. Set `AWS_PROFILE` to override it. Credentials stay with the signing process. Keep the API behind AWS_IAM.

```bash
# One-time setup for a new profile. Choose the SSO source named in DemoOperatorArn.
aws configure set role_arn "$(stack_output DemoRoleArn)" --profile fog-demo
aws configure set source_profile "$DEPLOY_PROFILE" --profile fog-demo
aws configure set region ap-south-1 --profile fog-demo
# For later sessions, sign in to the source profile first.
aws sso login --profile "$DEPLOY_PROFILE"
aws sts get-caller-identity --profile fog-demo
export AWS_PROFILE=fog-demo
# For a terminal demo run this with API_URL set from the stack.
bash scripts/demo.sh
# For a browser demo start this proxy, then run npm run dev in web.
python scripts/cloud_proxy.py --api-url "$API_URL"
```

If port 5174 is in use, pass `--web-port 5175` to the proxy and use `npm run dev -- --mode cloud --port 5175` in `web`. The proxy accepts browser origins only on the selected loopback port.

Email is **off by default**. Leave `ALERT_EMAIL` unset during development. Both SNS publishing and subscriptions require `EnableEmailAlerts=true` and an empty `TrustedProxyRoleName`. The browser also requires `VITE_ENABLE_EMAIL_ALERTS=true` at build time in cloud mode. Enabling this legacy feature in a trusted shared demo can trigger actual mail. `AlertEmailHashes` accepts comma-separated SHA-256 hashes of lowercase addresses. New, unapproved recipients get an on-screen-only trip with `emailStatus: unavailable`; no confirmation is sent. Confirm the first SNS subscription in your inbox. Trips created while the confirmation is pending succeed with `emailStatus: pending`, and the poller links them after confirmation. Already confirmed addresses reuse their subscription and update its filter. SNS stores the raw address; pending trips store only its digest. Each message has a `tripId` attribute, and each subscription matches only the associated trip IDs. Expired IDs are pruned when the same email is used again. [AWS documents up to 15 minutes for filter changes](https://docs.aws.amazon.com/sns/latest/dg/sns-subscription-filter-policies.html). Set up the trip in advance and use Reset for repeat runs. The app publishes escalations immediately; recoveries and same-severity itinerary updates wait for the cooldown and a current eligible evaluation. Actual delivery timing depends on SNS.

For the default normal trip on the BGM → UBL → SBC route, add 12 minutes and wait for the scheduled second reading. After Amber, add 15 minutes. Red should appear immediately. Click **Recover 27 min** (or apply `addMinutes: -27`) to remove the simulated delay, then show the lower-risk state on screen immediately. When email is explicitly enabled, leave the trip active and the scheduler enabled. An applicable recovery email is published after the cooldown (at least five minutes after the last alert by default), not immediately. To demonstrate silence, reset and freeze the feed. Check the stale warning at five minutes and follow the rising risk.

## Limits and cleanup

The signing proxy is for one trusted local operator. Public use needs per-user authorization. The shared topic must have no unfiltered subscribers. SNS may deliver a message more than once. A publish exception restores the reservation for retry using the event ID. An abrupt process exit between the conditional write and publish still needs a durable outbox for guaranteed recovery. Concurrent creations for the same address can race on the SNS filter. Eight logical index shards distribute due-trip writes and queries, but the serial poller is still sized for the demo; larger deployments need throughput measurements, bounded batches and parallel work dispatch. IAM and throttling protect this trusted-operator API; public use needs distinct, verified user identities for ownership checks.

Review any existing SNS subscriptions separately. Disabling the feature preserves the topic and subscriptions. Keep local credentials, generated builds and previous archives private. From the repository root, use `python backend/scripts/package_source.py` for a fresh source ZIP after staging any new source files. It includes working copies of tracked files only and excludes environments, caches, builds and local secrets. Never redistribute the original ZIP.


## RailRadar integration

Rehearse in simulated mode or use the synthetic local planner below. All committed RailRadar fixtures are invented. Real provider responses still need validation.

### Offline replay (Windows PowerShell)

In terminal 1, from the repository root (install backend development requirements first if needed):

```powershell
cd backend
.\.venv\Scripts\python.exe ..\web\scripts\local_api.py --replay --speed 10
```

In terminal 2, from the repository root:

```powershell
cd web
$env:VITE_ENABLE_LIVE = 'true'
npm.cmd run dev -- --mode integration
```

Open http://127.0.0.1:5174 and choose **Synthetic replay planner**. Use BGM → UBL → SBC,
today's IST dates (the onward date may be tomorrow near midnight), search trains, and choose
90001 and 90002. These identifiers, times, positions and delays are **invented test fixtures**.
The accelerated sequence demonstrates a changing delay and recovery; restart the local server
for a fresh run. 90003 is a synthetic alternative. No external API, AWS or email delivery is used.
Stop the local server with Ctrl+C. Run `backend\.venv\Scripts\python.exe web\scripts\smoke-replay.py`
from the root to verify the HTTP flow on an isolated loopback port.

### Optional RailRadar configuration

- Set template `FeedMode=live` (or `hybrid` for explicitly labelled what-if trips).
  Keep `simulated` for the safe baseline. The local-only replay mode is not a cloud template value.
- Rotate any previously exposed RailRadar key. Put the replacement in the configured
  `RailRadarKeyParameter` SSM **SecureString** (default /fog-mode/railradar/api-key).
  Never put a key in Git, frontend variables or Lambda environment values.
  The simulated stack denies the feed functions permission to read this parameter.
- Keep `RailRadarBillingPeriod` (default `2026-12`) stable until the provider confirms
  a billing reset. Then set a new unique ID for that period. Changing this ID creates a
  fresh counter. It does not reset provider usage. Check your actual remaining allowance
  in the dashboard, especially if another application uses the account.
- The [RailRadar Free plan](https://railradar.in/docs/rate-limits) lists 500 requests per
  billing month and 30 per minute. It lists no daily allowance. Check the
  [provider terms](https://railradar.in/terms) before enabling real calls.

| SAM parameter | Lambda variable | Default | Scope |
| --- | --- | ---: | --- |
| `RailRadarMonthlyLimit` | `RAILRADAR_MONTHLY_LIMIT` | 500 | Shared billing period |
| `RailRadarDailyLimit` | `RAILRADAR_DAILY_LIMIT` | 500 | Optional UTC-day cap, limited by the monthly budget |
| `RailRadarMinuteLimit` | `RAILRADAR_MINUTE_LIMIT` | 30 | Shared minute |

- Each request attempt, including retries, reserves DynamoDB counters. A rejected
  attempt can consume an earlier counter slot. If a run uses 30–40 requests, it consumes
  6–8% of the Free monthly budget. Both legs, planner searches and retries can push it higher.
- Shared cache keys: train + source journey date for live data, train number for schedules (24h),
  and route + boarding date for search (6h). A conditional refresh lease limits duplicate calls.
  Polling begins 90 minutes before scheduled interchange arrival, every 5 minutes, and every
  2 minutes in the final 30 minutes. A 3-second transport timeout, one transient retry,
  persisted circuit breaker and provider monthly-exhaustion flag protect the budget.
- The planner searches both legs using boarding dates, then verifies each selection against its
  timetable. The provider's source journey date can differ from the boarding date.
  Live and hybrid planning also try the **following boarding date**. The response
  shows the last date searched in `alternativesThrough` (IST). A failed lookup keeps
  the original date's results. The first two later trains get a scheduled platform only
  when the verified [timetable](https://railradar.in/docs/get-train-details) matches
  the chosen route and times. All other platforms stay `unknown`. Confirm at the station.
  These optional lookups add at most one [dated search](https://railradar.in/docs/trains-between-stations)
  and two timetable lookups at creation, plus any retries. The planner stops starting
  optional lookups after 15 seconds. Polls reuse the stored results.
- A usable inbound report is required. A failed provider request preserves cached observations
  and their original age. If the onward service has yet to start or has no usable report,
  the model uses its verified timetable with `leg2.delayMin=0`, `departureAssumed=true`,
  `departureIsEstimate=false` and `assumptionReason=not_started` or `no_report`.
  There is no synthetic report timestamp. The inbound age determines staleness.
  A real onward departure estimate replaces the assumption and its timestamp contributes
  to staleness. A cancelled or diverted service (including a skipped required stop)
  disables the estimate with `pMiss=null` and `feedStatus=onward_cancelled` or `onward_diverted`.
  Live alerts disclose the assumption. Hybrid displays risk without sending email.
  Risk is still an uncalibrated model using assumed walking times outside the demo interchange.
  The demo corridor projects known inbound distances onto existing map geometry;
  nationwide tracks are not validated and no onward GPS is invented.
- Live mode disables injection/freeze/reset. Hybrid delay overlays are explicitly simulated and
  do not send notifications. The browser never sees provider credentials, and the proxy only
  allows specific API routes.
- Real recorded journey replay, actual response-schema verification, provider terms confirmation,
  cloud end-to-end validation, real station transfer data and broader timetable coverage remain
  follow-up work. These limitations must be stated in the pitch. RailRadar is independent of
  Indian Railways; do not present it as official railway telemetry.
