#!/usr/bin/env bash
# Signed requests to an already deployed demo API; does not deploy anything.
set -euo pipefail
: "${API_URL:?Set API_URL to stack output}"
PROFILE="${AWS_PROFILE:-project-admin}"
REGION="${AWS_DEFAULT_REGION:-ap-south-1}"
export AWS_PAGER=""
CREDS="$(aws configure export-credentials --profile "$PROFILE" --format process)"
AK="$(python -c 'import json,sys; print(json.load(sys.stdin)["AccessKeyId"])' <<< "$CREDS")"
SK="$(python -c 'import json,sys; print(json.load(sys.stdin)["SecretAccessKey"])' <<< "$CREDS")"
TOKEN="$(python -c 'import json,sys; print(json.load(sys.stdin)["SessionToken"])' <<< "$CREDS")"
unset CREDS
trap 'unset AK SK TOKEN' EXIT
request() {
  local method="$1" path="$2"
  shift 2
  curl --fail-with-body -sS --aws-sigv4 "aws:amz:$REGION:execute-api" --user "$AK:$SK" \
    -H "x-amz-security-token: $TOKEN" -H 'Content-Type: application/json' -X "$method" "$API_URL$path" "$@"
}
T="$(python -c 'import time; print(int(time.time()))')"
CREATE="$(request POST /create-trip -d "{\"leg1\":{\"train\":\"L1\",\"scheduledArrivalEpoch\":$((T+600))},\"leg2\":{\"train\":\"L2\",\"scheduledDepartureEpoch\":$((T+1800)),\"platform\":\"3\"},\"riderProfile\":\"normal\"}")"
echo "$CREATE"
ID="$(python -c 'import json,sys; print(json.load(sys.stdin)["tripId"])' <<< "$CREATE")"
request POST /sim/delay -d "{\"tripId\":\"$ID\",\"addMinutes\":12}"; echo
request POST /sim/delay -d "{\"tripId\":\"$ID\",\"addMinutes\":0}"; echo
echo "Amber expected; confirm SNS email. Waiting for configured cooldown..."
sleep "${DEMO_COOLDOWN_SECONDS:-305}"
request POST /sim/delay -d "{\"tripId\":\"$ID\",\"addMinutes\":15}"; echo
request GET "/trip-state/$ID"; echo
echo "Red expected; confirm SNS email."
