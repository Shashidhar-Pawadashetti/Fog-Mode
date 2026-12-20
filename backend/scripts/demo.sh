#!/usr/bin/env bash
# Share the proxy's allowlist, profile and in-process SigV4 signing.
set -euo pipefail
: "${API_URL:?Set API_URL to stack output}"
exec python "$(dirname "$0")/demo.py"
