# Fog Mode — Cloud rehearsal checklist

This is an AWS-hosted **simulation**, not a live railway feed. The full corridor is
Belagavi (BGM) → Hubballi (UBL) → KSR Bengaluru (SBC). All later departures and
risk estimates are illustrative. Other nationwide station combinations are a
preview with straight-line distances, generic six-minute average walking times
and no next-service recommendations.

Email is off by default. Skip recipient, delivery and notification checks during development. The commands below leave alerts disabled. An approved shared demo needs [backend and frontend opt-in](../backend/README.md#signed-demo) before the optional email steps apply.

## Choose the rehearsal mode

Use **`FeedMode=simulated`** on AWS. Leave `VITE_ENABLE_LIVE` unset for this rehearsal.
The AWS badge identifies where the simulation runs. It does not mean that the train reports are live.
For a second offline example, follow the [synthetic replay instructions](../backend/README.md#offline-replay-windows-powershell).
Trains 90001, 90002 and 90003, their times and their delays are invented fixtures.

**Do not rehearse in live or hybrid mode.** Both require a valid RailRadar key in an SSM
SecureString and spend the same account quota. A 30–40 request run would use 6–8% of the
500-request Free monthly allowance. Searches, retries and polling both legs can cost more.
Confirm remaining usage and the actual reset date in the provider dashboard before any live use.
Keep the billing ID `2026-12` unchanged until a confirmed reset.

When describing the optional live feature, explain that a delayed inbound can trigger Red
before the onward train starts. **Assumed on schedule** uses the scheduled departure with
zero added minutes until there is a usable report. A cancellation or diversion blocks the estimate.
Later trains can include the following day. Show the last date searched and the IST time.
Verify scheduled platforms at the station. A missing or unverified platform appears as unknown.
Hybrid adds simulated delay and never emails riders.

## A. Before deploying

- [ ] Run pytest, web tests and the production build.
- [ ] Confirm AWS account, approved IAM/SSO deployment profile, region and stack name.
      The example below uses `project-dev`, `ap-south-1` and `fog-mode-dev`.
      Do not use a root-account access key.
- [ ] Sign in through SSO; confirm your account/role. Approve resource creation and
      associated AWS charges before deploying.
- [ ] Set `DEMO_OPERATOR_ARN` to the IAM role ARN of the trusted SSO operator
      (not the STS assumed-role session ARN).
- [ ] Ask each intended recipient for permission; collect only their approved
      addresses. Hash the normalized addresses locally; do not commit addresses,
      hashes, credentials, SSO tokens or API keys.
- [ ] Revoke/rotate the exposed RailRadar key with the provider if still active.
      Confirm the previous key is invalid, remove old ZIP copies and review usage.
      The simulated AWS rehearsal and local synthetic replay require no RailRadar key.
- [ ] Install Python 3.12 for native SAM builds, or start Docker Desktop and use
      `sam build --use-container`. SAM's runtime is Python 3.12.

## B. Build, deploy and seed (PowerShell)

These commands can create/update a real stack and enable scheduled work.
Use the approved SSO profile and exact target stack; do not blindly replace an
existing stack's recipient allowlist.

```powershell
Set-Location backend
$deploy = 'project-dev'
$region = 'ap-south-1'
$stack = 'fog-mode-dev'
aws sso login --profile $deploy
aws sts get-caller-identity --profile $deploy
sam validate --lint --region $region
sam build
# Or: sam build --use-container  (Docker must be running)

$env:DEMO_OPERATOR_ARN = Read-Host 'Trusted SSO IAM role ARN'
$approved = (Read-Host 'Comma-separated approved email addresses').Split(',')
$sha = [System.Security.Cryptography.SHA256]::Create()
try {
  $env:ALERT_EMAIL_HASHES = ($approved | ForEach-Object {
    $address = $_.Trim().ToLowerInvariant()
    if ($address) {
      [BitConverter]::ToString($sha.ComputeHash(
        [Text.Encoding]::UTF8.GetBytes($address))).Replace('-', '').ToLowerInvariant()
    }
  }) -join ','
} finally {
  $sha.Dispose()
  Remove-Variable approved,address -ErrorAction SilentlyContinue
}

sam deploy --stack-name $stack --region $region --profile $deploy --resolve-s3 `
  --capabilities CAPABILITY_IAM --parameter-overrides `
  "SchedulerState=ENABLED" "AlertCooldownSeconds=300" `
  "FeedMode=simulated" "RailRadarBillingPeriod=2026-12" `
  "DemoOperatorArn=$env:DEMO_OPERATOR_ARN" "AlertEmailHashes=$env:ALERT_EMAIL_HASHES" `
  --no-fail-on-empty-changeset
# Continue only if deployment succeeded.
function StackOutput($key) {
  aws cloudformation describe-stacks --stack-name $stack --region $region `
    --profile $deploy --query "Stacks[0].Outputs[?OutputKey=='$key'].OutputValue | [0]" --output text
}
$seed = StackOutput 'SeedFunctionName'
aws lambda invoke --profile $deploy --region $region --function-name $seed .aws-sam/seed-result.json
Get-Content .aws-sam/seed-result.json
$env:API_URL = StackOutput 'ApiUrl'
$demoArn = StackOutput 'DemoRoleArn'
aws configure set role_arn $demoArn --profile fog-demo
aws configure set source_profile $deploy --profile fog-demo
aws configure set region $region --profile fog-demo
aws sts get-caller-identity --profile fog-demo
$env:AWS_PROFILE = 'fog-demo'
Remove-Item Env:ALERT_EMAIL_HASHES -ErrorAction SilentlyContinue
& .\.venv\Scripts\python.exe scripts/cloud_proxy.py --api-url $env:API_URL
```

Check seed result (three stations, four services), enabled scheduler and working
proxy. Use a prepared Python environment with backend requirements installed.
Do not continue after a command error. If port 5174 is occupied, stop the previous
local dev server or restart the signing proxy with `--web-port 5175`.

In a separate PowerShell window, from the repository root:

```powershell
Set-Location web
npm.cmd ci
npm.cmd run dev -- --mode cloud
# If using the alternate proxy port: npm.cmd run dev -- --mode cloud --port 5175
```

Open the loopback URL and verify the visible **Simulated · AWS** badge. In local
integration mode the badge says **Simulated · Local**; local tests send no real email.

## C. Run two fresh-trip rehearsals

For **each** run:
- [ ] Create the BGM–UBL–SBC journey, normal profile, arrival in 10 minutes and
      a 20-minute transfer gap. Start in Clear (no alert).
- [ ] Select an approved address. If `emailStatus: pending`, confirm the SNS
      message. Wait for the scheduler to link it and verify `subscribed`;
      SNS filter updates can take up to 15 minutes. `unavailable` means
      screen-only monitoring for a new unapproved address. Use a fresh trip for
      each rehearsal, and wait for filter propagation before injecting delay.
- [ ] Add 12 minutes. Wait at least 60 seconds for the second qualifying reading.
      Verify Amber on screen and one application alert event for Amber.
- [ ] Add 15 more minutes. Verify immediate Red and one application alert event
      for Red. Show illustrative alternative departures and platforms.
- [ ] Recover 27 minutes. Verify the UI reflects the lower risk. Do not reset
      before checking pending recovery. Verify no recovery email during the
      first 300 seconds after the previous publish; leave the trip active
      and wait for the next eligible evaluation to publish the current recovery.
- [ ] Check actual delivery with the confirmed inbox. SNS is at-least-once;
      use eventId when checking duplicate delivery. Escalation skips cooldown;
      repeated fluctuations returning to the last published severity must not
      trigger repeated warnings during cooldown.
- [ ] Record observed results, actual timestamps and any failures; do not claim
      cloud delivery if it is unverified.

## D. Fallback and presentation

- [ ] Keep `web/recordings/Fog-Mode-API.mp4` and
      `web/recordings/Fog-Mode-Backup.mp4` available offline.
- [ ] If AWS or network fails, show the prerecorded demonstration or local
      integration mode, with the correct source label. Do not present a backup
      as a live AWS run.
- [ ] Say explicitly that the corridor uses simulated reports, illustrative
      probabilities and synthetic services, and other routes are previews.
      Never advise passengers to run or rely on these estimates for actual
      departure times; refer to station announcements.
- [ ] Tear down/disable temporary cloud resources after the event per the approved
      cost and retention plan. Do not delete a shared stack without its owner's approval.

## E. Production backlog (not part of this demo)

Permitted live data and timetables, validated transfer times and historical
risk calibration; per-user authorization and abuse controls; per-user
notifications with unsubscribe and delivery tracking; audit records;
alarms, dead-letter queues, backups, encryption and separate environments;
real-AWS integration, load and failure-recovery tests; larger-scale polling
and cost controls.
