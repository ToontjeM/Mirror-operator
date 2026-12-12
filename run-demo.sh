#!/usr/bin/env bash
# Run the whole demo, or a range of steps.
#   ./run-demo.sh            all steps (00-09)
#   ./run-demo.sh 04 06      steps 04 through 06
#   DRY_RUN=1 ./run-demo.sh  rehearse without touching anything
#   AUTO=1 ./run-demo.sh     no pause between commands
set -euo pipefail
cd "$(dirname "$0")"

from=$((10#${1:-00})); to=$((10#${2:-09}))
for s in scripts/[0-9][0-9]-*.sh; do
  n=$((10#$(basename "$s" | cut -c1-2)))
  if [ "$n" -ge "$from" ] && [ "$n" -le "$to" ]; then
    bash "$s"
  fi
done
echo; echo "Demo complete. Reset with: bash scripts/99-cleanup.sh"
