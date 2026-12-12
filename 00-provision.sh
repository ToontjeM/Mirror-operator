#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

step 00 "Provision: check prerequisites"
say "We need oc, oc-mirror (v2), opm, a container CLI (docker/podman) and jq, plus a reachable cluster."

missing=0
for t in oc oc-mirror opm "$CTR" jq; do
  if command -v "$t" >/dev/null 2>&1; then
    printf '  ok      %s\n' "$t"
  else
    printf '  MISSING %s\n' "$t"; missing=1
  fi
done
if [ "$missing" = 1 ] && [ "${DRY_RUN:-0}" != 1 ]; then exit 1; fi

run 'oc-mirror --v2 version || oc-mirror version'
run 'oc whoami --show-server && oc get clusterversion version -o jsonpath="{.status.desired.version}{\"\n\"}"'
say "Check: the cluster minor version must match OCP_MINOR=${OCP_MINOR:-?} (catalog tag v${OCP_MINOR:-?})."
