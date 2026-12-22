# Fog Mode

Fog Mode simulates a two-train connection. The feed, train positions, walking times, later services and miss probabilities are illustrative. Check official railway information for actual journeys. No verified train provider is connected.

## Run locally

With Node 22, run `npm ci` and `npm run dev -- --mode mock` in `web`. Open the local URL with `?tracksOnly` to skip external basemap requests. The default cloud mode expects a separate signing proxy. For the real Python handlers with local AWS substitutes, follow the [Moto integration instructions](web/README.md#checks).

| Check | Run from | Commands |
| --- | --- | --- |
| Python 3.12 and Moto | `backend` in a virtual environment | `python -m pip install -r requirements-dev.txt`, then `python -m pytest -q` |
| SAM | `backend` | `sam validate --lint --region ap-south-1`, then `sam build` |
| TypeScript and builds | `web` | `npm ci`, `npm test`, `npm run build`, `npm run build -- --mode mock` |
| Chrome smoke test | `web` after production build | `node scripts/cloud.mjs` intercepts the API locally |

See [web checks](web/README.md#checks) for playback and mobile tests and the [backend contract](backend/README.md#trip-contract) for payloads. Neither CI workflow deploys infrastructure. Keep AWS credentials, signing keys, passwords and session tokens out of the repository, browser bundle and all Vite variables.

## Current production hosting

The [live application](https://j1utcpapji.execute-api.ap-south-1.amazonaws.com/) serves the frontend and API from one HTTPS origin. The frontend hosting, static paths and shared HTTP Basic Auth are managed outside [the SAM template](backend/template.yaml), which defines the backend API with `AWS_IAM` at `/dev`. See [Production deployment](docs/PRODUCTION_DEPLOYMENT.md) for current routes, manual releases, read-only smoke checks and rollback. The per-user checklist below describes future work.

## Release checklist for operators

The public HTTPS origin and authentication layer are managed outside this repository. Shared Basic Auth provides shared demo access only. Leave the live environment unchanged while testing a separate staging stack.

1. **Protect the public origin.** Require a per-user session through Cognito or another OIDC provider. Verify issuer, client audience, signature, expiration and session validity on the server. Use secure, HTTP-only session cookies, same-origin checks and CSRF protection for writes. Enforce request limits per user. Clear the app on logout. Keep the loopback development proxy private.
2. **Configure the trusted signer.** Give a dedicated, same-account service role permission to invoke only the five [demo API operations](backend/template.yaml) on the intended stage. Only the authenticated proxy should be able to assume it. Strip every incoming `X-Fog-Subject` header and send a single, stable opaque identifier for the verified issuer and subject, 16–128 URL-safe letters, digits, underscores or hyphens. Use a server-side user mapping. Never use email or an ID supplied by the browser. Include the header in the server-side SigV4 signature.
3. **Enable proxy-supplied identity.** Set the SAM parameter `TrustedProxyRoleName` to that role's name. The handler checks [API Gateway's IAM caller ARN](https://docs.aws.amazon.com/apigateway/latest/developerguide/api-gateway-mapping-template-reference.html) against the [assumed role session](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_identifiers.html) and stores the subject only on the trip row. Verify the ARN shape in staging. With an empty parameter the backend uses the authenticated API request context. Callers sharing a gateway principal share ownership. Legacy trips without an owner are inaccessible. The static `mock` example requires authentication and contains no user data. Restrict direct Lambda invocation to trusted services.
4. **Route requests.** Serve `web/dist/index.html` at `/` and preserve `/assets/*`, `/data/*` and `/favicon.svg`. Cache hashed assets, revalidate HTML and station data, and disable caching for all API responses. The default build calls `/api/create-trip`, `/api/trip-state/{tripId}` and `/api/sim/{delay,freeze,reset}`. Strip only `/api`, prefix the SAM stage `/dev` once, then sign for `execute-api`. Keep `AWS_IAM` enabled. Preserve API status codes and JSON on errors. Do not use a single-page fallback for API paths. If the existing origin uses unprefixed API paths, keep the aliases and configure HTTP mode with `VITE_API_BASE_URL=/`.
5. **Review the staging change set.** Check IAM, table retention, schedule, alarm costs and deployment outputs before any approved rollout. Leave `EnableEmailAlerts=false` and `VITE_ENABLE_EMAIL_ALERTS=false`. Per-user mode always disables the shared SNS workflow. Avoid logging request bodies, identity headers or credentials. Seed the isolated station and timetable tables once. Verify the scheduler advances due trips and select a separate operational destination for the [API 5XX](https://docs.aws.amazon.com/apigateway/latest/developerguide/api-gateway-metrics-and-dimensions.html) and poller error alarms. They have no notification actions by default.
6. **Test before release.** Verify the root, assets, station data and authenticated API over HTTPS. With two accounts, test create, read, delay, freeze and reset. Confirm missing identities return 401, cross-user reads and writes return 403, and expired sessions stop polling. Check simulated labels, stale data and Clear → Amber → Red → Reset. Load-test the existing five requests/second stage limit and serial poller before expanding access. Monitor throttling, poll duration and failed ticks. No rail safety or availability guarantees are implied.
7. **Roll back safely.** Keep the previous static build and stack template. Restore compatible versions together while keeping identity checks enabled and email disabled. Do not switch public traffic to shared mode to recover access. Review data migration separately if historical trips must be retained.
