#!/bin/bash
# Auto-restart agent: if agent exits with code 42 (user changed),
# restart automatically. Any other exit code or Ctrl+C stops the loop.
#
# Usage: bash scripts/run_agent.sh

cd "$(dirname "$0")/.."
AGENT_LOG="${AGENT_LOG:-/tmp/agent.log}"
PID_FILE="${PID_FILE:-/tmp/mimo_agent.pid}"
PYTHON="${PYTHON:-.venv/bin/python}"

echo "$$" > /tmp/run_agent_wrapper.pid

while true; do
    echo "[$(date '+%H:%M:%S')] Starting agent..." >> "$AGENT_LOG"
    $PYTHON -m src.agent
    exit_code=$?
    echo "[$(date '+%H:%M:%S')] Agent exited with code $exit_code" >> "$AGENT_LOG"
    if [ "$exit_code" != "42" ]; then
        echo "[$(date '+%H:%M:%S')] Stopping (non-restart exit)" >> "$AGENT_LOG"
        break
    fi
    echo "[$(date '+%H:%M:%S')] User changed, restarting agent..." >> "$AGENT_LOG"
    sleep 1
done
