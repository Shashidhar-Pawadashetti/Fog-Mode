# Fog Mode production deployment

The [public application](https://j1utcpapji.execute-api.ap-south-1.amazonaws.com/) serves the frontend and API from one HTTPS origin in `ap-south-1`. The shared HTTP Basic Auth username is `demo`. Obtain the password separately. Keep it out of source control, build settings and logs.

This guide records the operator-supplied live setup and the routes in the working tree. The live configuration and deployed build were not queried. In the default demo the train feed, positions, later services, walking times and risk estimates are simulated or illustrative.

## What the repository manages

[backend/template.yaml](../backend/template.yaml) defines the backend stack.

- `FogApi` is a REST API with stage `dev`, default authorizer `AWS_IAM` and request throttling. The `ApiUrl` stack output ends in `/dev`.
- Seven Python Lambda functions handle train searches, trip creation, state reads, simulator actions, risk evaluation, polling and seeding. The template includes an EventBridge schedule, function permissions and an optional demo invocation role.
- DynamoDB stores trips, cached feed reports, stations and the timetable. The template also defines an SNS topic, conditional email permissions, log groups and CloudWatch alarms.

The frontend source and public data are in `web/`. The public host's artifact publishing procedure, root and static file routes, Basic Auth challenge, credential storage and same-origin API routing are external to this template. The repository does not identify the live hosting integration, its release identifier or the mechanism used to reach the backend. Both [CI workflows](../.github/workflows/) run checks only.

## Frontend and API paths

| Public GET path | Content from the frontend build |
| --- | --- |
| `/` | `web/dist/index.html` |
| `/favicon.svg` | Application icon |
| `/assets/*` | Vite-generated JavaScript, styles and fonts |
| `/data/stations.json` | Station directory |
| `/data/corridor.geojson` | Demo corridor geometry |
| `/data/tracks.geojson`, `/data/credits.html` | Track geometry and data attribution |

The [default web client](../web/src/api/service.ts) uses the same public origin with the following paths. The SAM column shows the corresponding path on the backend API host, including the stage.

| Method | Default browser path | SAM backend path |
| --- | --- | --- |
| POST | `/api/planner/trains` (optional planner) | `/dev/planner/trains` |
| POST | `/api/create-trip` | `/dev/create-trip` |
| GET | `/api/trip-state/{tripId}` | `/dev/trip-state/{tripId}` |
| POST | `/api/sim/delay` | `/dev/sim/delay` |
| POST | `/api/sim/freeze` | `/dev/sim/freeze` |
| POST | `/api/sim/reset` | `/dev/sim/reset` |

The optional planner route is present in the repository. Its availability on the public host has not been verified. Keep `FeedMode=simulated` for the demo. Offline replay uses synthetic fixtures. Provider modes require [separate backend configuration and validation](../backend/README.md#railradar-integration).

The same-origin arrangement is confirmed by the operator. The exact public API prefix depends on the deployed build. HTTP mode can override it through `VITE_API_BASE_URL` and `VITE_TRIP_STATE_URL`. A base of `/` produces `/create-trip`, `/trip-state/{tripId}` and `/sim/*`. Confirm the current paths from the saved release settings or the browser network log before publishing. Preserve the existing mapping. Do not append `/dev` to the public homepage URL.

## Authentication boundaries

Basic Auth challenges an unauthenticated browser at `/` with HTTP 401. The shared username and password grant access to the public application. They do not grant AWS permissions.

The SAM API requires a caller with `execute-api:Invoke` permission and an AWS SigV4 signature. Basic credentials cannot sign a SAM request. Keep AWS credentials and signing operations out of the browser. [Vite's proxy](../web/vite.config.ts) and the [loopback signing script](../backend/scripts/cloud_proxy.py) describe local development only. Their presence does not establish how production forwards or signs requests.

## Manual release procedure

These steps apply to a separately approved release. Documentation and smoke-script changes alone require no deployment.

1. Record the current public release identifier, frontend build settings, route configuration, Basic Auth secret reference and backend stack revision. Retain the previous complete frontend artifact and backend package. Obtain the external host's publishing and restore instructions from its operator.
2. For a frontend release, use the existing production settings and run `npm ci`, `npm test` and `npm run build` from `web/`. Package the contents of `web/dist/` together, including the icon, assets and data. Keep credentials out of `VITE_*`.
3. For a backend change only, confirm the existing target stack, region, parameters and `ApiUrl` with the operator. Run backend tests, `sam validate --lint` and `sam build` from `backend/`. Review the change set for replacements, deletions and unexpected permission or schedule changes before applying an approved update to that stack. A SAM update does not publish the UI or configure Basic Auth. Do not reseed existing tables or enable email as a release check.
4. For frontend changes, publish the complete artifact using the existing external release process. Keep the public origin, path mappings and authentication settings intact. If files are published individually, publish dependencies before switching the root HTML and retain assets referenced by the previous release.
5. Run the read-only checks below and inspect the browser for failed asset loads or routing errors. Record the release and results without credentials.

## Read-only smoke test

The [script](../scripts/production-smoke-test.sh) requires Bash, curl, `mktemp` and Node.js. From the repository root, use a trusted shell with tracing disabled. The subshell keeps the password out of shell history and discards the exported variables when it exits.

```bash
(
  set +x
  export PUBLIC_URL='https://j1utcpapji.execute-api.ap-south-1.amazonaws.com/'
  export BASIC_AUTH_USER='demo'
  read -r -s -p 'Basic Auth password: ' BASIC_AUTH_PASSWORD || exit 1
  printf '\n'
  export BASIC_AUTH_PASSWORD
  bash scripts/production-smoke-test.sh
)
```

The script expects 401 for an anonymous homepage GET. With Basic Auth it expects 200 for the homepage, icon, station directory and corridor geometry, parses the station JSON and expects 404 for `/api/__fog_mode_smoke_missing__`. It stops on the first failure with a nonzero exit code. Redirects fail the status check. A 200 HTML fallback on the missing route also fails. The script makes no trip, simulator or email requests. These checks do not prove that valid backend operations work.

## Rollback

1. Stop the rollout if authentication, routing or asset checks fail. Keep access protection enabled. Record the failing path, status and release identifier without headers or response bodies.
2. Restore the prior complete frontend artifact through the existing host. Restore the previous routing and secret reference if those settings changed. Ensure the restored HTML can still load its matching hashed assets and data.
3. If the backend also changed, use the existing stack's rollback procedure or a reviewed update with the previous compatible package, template and parameters. Preserve tables and subscriptions. Do not delete the stack or overwrite data to undo a code release.
4. Repeat the read-only checks, confirm the prior release is serving and review backend errors. Escalate unresolved issues to the operator responsible for the affected layer.
