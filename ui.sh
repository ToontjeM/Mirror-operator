#!/usr/bin/env bash
# Start the web UI for the demo: http://localhost:8096 (override with UI_PORT).
# The UI runs on the host because the step scripts need crc, oc, oc-mirror and podman/docker.
set -euo pipefail
cd "$(dirname "$0")"

command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 1; }
if [ ! -d .venv ]; then
  echo "==> Creating .venv and installing Flask"
  python3 -m venv .venv
  .venv/bin/pip install -q -r app/requirements.txt
fi

export UI_PORT="${UI_PORT:-8096}"
echo "==> Web UI: http://localhost:${UI_PORT}   (Ctrl-C to stop)"
exec .venv/bin/python app/app.py
