#!/usr/bin/env bash
# Stop the web UI started by ./ui.sh (the process listening on UI_PORT, default 8096).
# A running step is stopped with it, so use the Stop button first if one is in progress.
set -euo pipefail
cd "$(dirname "$0")"

PORT="${UI_PORT:-8096}"
pids="$(lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null || true)"
if [ -z "$pids" ]; then
  echo "The UI is not running on port $PORT."
  exit 0
fi

for pid in $pids; do
  # Only stop our own app, never some other service that happens to use the port.
  if ps -o command= -p "$pid" | grep -q "app/app.py"; then
    kill "$pid"
    echo "Stopped the UI (pid $pid, port $PORT)."
  else
    echo "Port $PORT is used by something else (pid $pid); not stopping it." >&2
    exit 1
  fi
done
