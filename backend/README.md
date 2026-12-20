# Fog Mode backend

Fog Mode estimates connection risk at a selected Indian railway interchange with **simulated reports**. The end-to-end demo is **Belagavi (BGM) → Hubballi (UBL) → KSR Bengaluru (SBC)**. The AWS demo uses EventBridge Scheduler, Lambda, DynamoDB and SNS. Only this exact corridor has mapped track, seeded station transfer data and synthetic later services L3, L4 and L5 at +35, +70 and +120 minutes from the rider's planned L2 departure. The probabilities, walking times and intermediate stop distances are illustrative, not calibrated forecasts. Confirm actual travel options with station staff or official announcements.

No RailRadar key is needed. The root `FEED_MODE` example is a placeholder. Changing it has no effect.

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

The [Backend checks workflow](../.github/workflows/backend.yml) installs the developer requirements and runs pytest on pushes and pull requests affecting `backend/**` or the workflow itself; it can also be run manually. Moto tests use local AWS substitutes and send no email. For a browser rehearsal, see the [web instructions](../web/README.md). With `sam local start-api --port 3001`, only `GET /trip-state/mock` works without tables. That endpoint serves the [contract example](contract/trip-state.example.json).

## Trip contract

`POST /create-trip` accepts both legs in Unix seconds, an optional `email` and the profile `normal`, `luggage` or `step-free`. Choose an arrival in the next 24 hours and a departure within six hours after that. Example request using a clock called `now` in seconds

```js
{
  leg1: {train: "L1", scheduledArrivalEpoch: now + 600},
  leg2: {train: "L2", scheduledDepartureEpoch: now + 1800, platform: "3"},
  originId: "BGM", interchangeId: "UBL", destinationId: "SBC",
  riderProfile: "normal", email: "rider@example.org"
}
```

The three station fields default to BGM, UBL and SBC for existing clients. Use three distinct uppercase codes from the [station directory](../web/README.md#india-station-directory). For example, NDLS → HWH → MAS simulates a transfer at Howrah. Unknown or repeated codes return HTTP 400. The response includes all three fields in `route` and retains them on reset.

Lambda loads the compact `src/stations.json` lookup once per execution environment. Only the original corridor uses the three DynamoDB station seeds and synthetic timetable. Other connections assume one inbound call, an illustrative six-minute average transfer with two-minute spread and a 15% platform-change probability. Distance and progress use the great-circle separation of the first two stations. There is no verified track, train availability or timetable for these trips, so `nextServices` is empty.

| Operation | Effect |
| --- | --- |
| `GET /trip-state/{tripId}` | Returns the snapshot with age and `dataStale`. Reading a snapshot does not advance the simulation. |
| `POST /sim/delay` | Send `tripId` and `addMinutes` between -120 and 120. Zero requests another evaluation. |
| `POST /sim/freeze` | Send `tripId` and a boolean `freeze`. The last report ages until resumed. |
| `POST /sim/reset` | Send `tripId`. Replays the original arrival and departure offsets from now, renews expiration and clears delays, streaks and alert history, even after arrival. |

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
  --parameter-overrides SchedulerState=ENABLED DemoOperatorArn="$DEMO_OPERATOR_ARN" \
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

The stack's optional `DemoRole` grants only `execute-api:Invoke` for the five API routes on this stage. Configure a new `fog-demo` profile to assume this role from the SSO operator's profile. The proxy and script use `fog-demo` by default. Set `AWS_PROFILE` to override it. Credentials stay with the signing process. Keep the API behind AWS_IAM.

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

For email, enter a preapproved address in the browser or set `ALERT_EMAIL` for the terminal demo. `AlertEmailHashes` accepts comma-separated SHA-256 hashes of lowercase addresses. New, unapproved recipients get an on-screen-only trip with `emailStatus: unavailable`; no confirmation is sent. Confirm the first SNS subscription in your inbox. Trips created while the confirmation is pending succeed with `emailStatus: pending`, and the poller links them after confirmation. Already confirmed addresses reuse their subscription and update its filter. SNS stores the raw address; pending trips store only its digest. Each message has a `tripId` attribute, and each subscription matches only the associated trip IDs. Expired IDs are pruned when the same email is used again. [AWS documents up to 15 minutes for filter changes](https://docs.aws.amazon.com/sns/latest/dg/sns-subscription-filter-policies.html). Set up the trip in advance and use Reset for repeat runs. The app publishes escalations immediately; recoveries and same-severity itinerary updates wait for the cooldown and a current eligible evaluation. Actual delivery timing depends on SNS.

For the default normal trip on the BGM → UBL → SBC route, add 12 minutes and wait for the scheduled second reading. After Amber, add 15 minutes. Red should appear immediately. Click **Recover 27 min** (or apply `addMinutes: -27`) to remove the simulated delay, then show the lower-risk state on screen immediately. Leave the trip active and the scheduler enabled: an applicable recovery email is published after the cooldown (at least five minutes after the last alert by default), not immediately. To demonstrate silence, reset and freeze the feed. Check the stale warning at five minutes and follow the rising risk.

## Limits and cleanup

The signing proxy is for one trusted local operator. Public use needs per-user authorization. The shared topic must have no unfiltered subscribers. SNS may deliver a message more than once. A publish exception restores the reservation for retry using the event ID. An abrupt process exit between the conditional write and publish still needs a durable outbox for guaranteed recovery. Concurrent creations for the same address can race on the SNS filter. Eight logical index shards distribute due-trip writes and queries, but the serial poller is still sized for the demo; larger deployments need throughput measurements, bounded batches and parallel work dispatch. IAM and throttling protect this trusted-operator API; production use also needs trip ownership and recipient authorization.

Unsubscribe test addresses and remove the stack after the event when monitoring is no longer needed. Keep local credentials, generated builds and previous archives private. From the repository root, use `python backend/scripts/package_source.py` for a fresh source ZIP after staging any new source files. It includes working copies of tracked files only and excludes environments, caches, builds and local secrets. Never redistribute the original ZIP.
