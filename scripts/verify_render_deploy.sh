#!/usr/bin/env bash
set -euo pipefail

trap 'rm -f /tmp/omniverse_health.txt /tmp/omniverse_gate.json' EXIT

BASE_URL="${1:-https://pi-omniverse-1.onrender.com}"
GATE_PATH="/api/v1/lyo/eval-settlement"

python -W error -m unittest discover -s tests -p "test_*.py" -q
echo "unittest=OK"

git fetch -q origin
LOCAL_SHA="$(git rev-parse HEAD)"
REMOTE_SHA="$(git rev-parse origin/main)"

echo "commit_local=${LOCAL_SHA:0:7} commit_remote=${REMOTE_SHA:0:7}"
test "$LOCAL_SHA" = "$REMOTE_SHA"

STATUS_LINE="$(git status --porcelain)"
if [ -n "$STATUS_LINE" ]; then
  echo "dirty_worktree"
  exit 1
fi
echo "worktree=clean"

HEALTH_CODE=""
HEALTH_TIME=""
for attempt in 1 2 3; do
  HEALTH_META="$(curl -sS -o /tmp/omniverse_health.txt -w "%{http_code} %{time_total}" "${BASE_URL}/")"
  HEALTH_CODE="${HEALTH_META%% *}"
  HEALTH_TIME="${HEALTH_META##* }"
  echo "health_http=${HEALTH_CODE} time=${HEALTH_TIME}s attempt=${attempt}"
  if [ "$HEALTH_CODE" = "200" ]; then
    break
  fi
  if [ "$HEALTH_CODE" = "429" ] && [ "$attempt" -lt 3 ]; then
    sleep "$((attempt * 15))"
    continue
  fi
  break
done
test "$HEALTH_CODE" = "200"

GATE_CODE="$(curl -sS -o /tmp/omniverse_gate.json -w "%{http_code}" -X POST "${BASE_URL}${GATE_PATH}")"
GATE_BODY="$(cat /tmp/omniverse_gate.json)"
echo "gate_http=${GATE_CODE} body=${GATE_BODY}"
test "$GATE_CODE" = "403"
echo "$GATE_BODY" | grep -q "missing_sovereign_approval_credentials"

echo "verify=OK"
