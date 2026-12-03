#!/usr/bin/env bash
# Smoke test for the docker compose stack. Used by CI after `docker compose up --wait`.
# Checks liveness, readiness (database reachable, migrations applied) and that the API
# refuses unauthenticated requests. Exits non-zero on the first failure.
set -euo pipefail

BASE="${PIVAAN_BASE_URL:-http://127.0.0.1:8000}"

check() {
  local path="$1" want="$2" got
  got=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$BASE$path" || true)
  if [[ "$got" != "$want" ]]; then
    echo "FAIL $path expected $want got $got" >&2
    exit 1
  fi
  echo "ok   $path -> $got"
}

check /api/health 200
check /api/ready 200
check /api/cases 401        # no key: must be refused
echo "smoke test passed against $BASE"
