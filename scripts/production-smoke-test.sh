#!/usr/bin/env bash
# Run with PUBLIC_URL, BASIC_AUTH_USER and BASIC_AUTH_PASSWORD in the environment.
set +x
set -euo pipefail

: "${PUBLIC_URL:?Set PUBLIC_URL to the public HTTPS origin}"
: "${BASIC_AUTH_USER:?Set BASIC_AUTH_USER}"
: "${BASIC_AUTH_PASSWORD:?Set BASIC_AUTH_PASSWORD}"
export -n BASIC_AUTH_USER BASIC_AUTH_PASSWORD

origin=${PUBLIC_URL%/}
if [[ ! $origin =~ ^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?$ ]]; then
  echo 'PUBLIC_URL must be an HTTPS origin without credentials, path, query or fragment.' >&2
  exit 2
fi
if [[ $BASIC_AUTH_USER == *:* || $BASIC_AUTH_USER == *[[:cntrl:]]* || $BASIC_AUTH_PASSWORD == *[[:cntrl:]]* ]]; then
  echo 'Invalid Basic Auth credentials.' >&2
  exit 2
fi

umask 077
stations=$(mktemp)
trap 'rm -f -- "$stations"' EXIT

# Supply curl's quoted user option on stdin. Escape backslashes and quotes.
credentials="$BASIC_AUTH_USER:$BASIC_AUTH_PASSWORD"
credentials=${credentials//\\/\\\\}
credentials=${credentials//\"/\\\"}
unset BASIC_AUTH_USER BASIC_AUTH_PASSWORD

check() {
  local path=$1 expected=$2 auth=$3 output=${4:-/dev/null} status
  # Disable curlrc and never follow redirects or include response bodies in logs.
  local -a args=(-q --silent --proto '=https' --connect-timeout 10 --max-time 30
                 --output "$output" --write-out '%{http_code}' "$origin$path")
  if [[ $auth == authenticated ]]; then
    status=$(printf 'user = "%s"\n' "$credentials" | curl "${args[@]}" --basic --config -) || {
      echo "FAIL $auth GET $path (request failed)" >&2
      exit 1
    }
  else
    status=$(curl "${args[@]}") || {
      echo "FAIL $auth GET $path (request failed)" >&2
      exit 1
    }
  fi
  if [[ $status != "$expected" ]]; then
    echo "FAIL $auth GET $path (expected $expected, got $status)" >&2
    exit 1
  fi
  if [[ $output == "$stations" ]]; then
    node -e 'JSON.parse(require("node:fs").readFileSync(0, "utf8"))' < "$stations" 2>/dev/null || {
      echo "FAIL GET $path (expected valid JSON, requires Node.js)" >&2
      exit 1
    }
  fi
  echo "PASS $auth GET $path ($status)"
}

check / 401 unauthenticated
check / 200 authenticated
check /favicon.svg 200 authenticated
check /data/stations.json 200 authenticated "$stations"
check /data/corridor.geojson 200 authenticated
check /api/__fog_mode_smoke_missing__ 404 authenticated
