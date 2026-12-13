#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

step 00 "Provision: start OpenShift Local and check prerequisites"

step 00a "Clean slate"
say "Remove the files a previous run left behind (generated/, oc-mirror's working-dir and the disk-mode archive),"
say "so no stale log, ImageSetConfiguration, cluster-resources or archive can be mistaken for this run's output."
say "oc-mirror's image cache (~/.oc-mirror) is kept, so mirroring stays fast."
run 'rm -rf "${GEN:?}"/* "${MIRROR_DIR:?}/working-dir" "${MIRROR_DIR:?}"/mirror_*.tar'

step 00b "Start OpenShift Local"
say "The demo runs on OpenShift Local (crc). Start it if it is not running yet (takes a few minutes),"
say "then log in as kubeadmin with the credentials crc reports."
if [ "$MANAGE_CRC" = 1 ]; then
  if in_scope; then
    command -v crc >/dev/null 2>&1 || { echo "crc not found. Install OpenShift Local or set MANAGE_CRC=0." >&2; exit 1; }
    if crc_running; then
      note "OpenShift Local is already running."
    else
      run 'crc start'
    fi
  fi
  run 'crc_login'
else
  note "MANAGE_CRC=0: using whatever cluster 'oc' is currently logged in to."
fi

step 00c "Check the tools and the cluster"
say "We need oc, oc-mirror (v2), opm, a container CLI (docker/podman) and jq, plus a reachable cluster."
say "The cluster minor version must match OCP_MINOR=${OCP_MINOR:-?} (catalog tag v${OCP_MINOR:-?})."
if in_scope; then
  missing=0
  for t in oc oc-mirror opm "$CTR" jq; do
    if command -v "$t" >/dev/null 2>&1; then
      printf '  ok      %s\n' "$t"
    else
      printf '  MISSING %s\n' "$t"; missing=1
    fi
  done
  if [ "$missing" = 1 ] && [ "${DRY_RUN:-0}" != 1 ]; then exit 1; fi
fi

run 'oc-mirror --v2 version || oc-mirror version'
run 'oc whoami --show-server && oc get clusterversion version -o jsonpath="{.status.desired.version}{\"\n\"}"'
