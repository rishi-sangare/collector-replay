#!/usr/bin/env bash
# Start the agent, run the synthetic callers against it, grade, store in Postgres, gate.
#   scripts/suite.sh [harness args...]       e.g. scripts/suite.sh -c c01 -c c07 --record
# Env: GATE_ARGS (passed to qa.gate), SCORE_ARGS (passed to qa.score), AGENT_PORT (18110)
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${AGENT_PORT:-18110}"
mkdir -p reports
LOG="reports/agent.log"

uv run uvicorn agent.server:app --host 127.0.0.1 --port "$PORT" > "$LOG" 2>&1 &
AGENT_PID=$!
trap 'kill $AGENT_PID 2>/dev/null || true' EXIT
for _ in $(seq 1 60); do
  curl -fs "127.0.0.1:$PORT/health" > /dev/null && break
  sleep 1
done
curl -fs "127.0.0.1:$PORT/health" > /dev/null || { echo "agent did not start"; tail -50 "$LOG"; exit 1; }

uv run python -m harness.run --port "$PORT" "$@"
uv run python -m qa.score ${SCORE_ARGS:-}
uv run python -m qa.gate ${GATE_ARGS:-}
