#!/usr/bin/env bash
# Shared helpers for the demo steps. Sourced, not executed.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GEN="$ROOT/generated"
mkdir -p "$GEN"

if [ -f "$ROOT/env.sh" ]; then
  # shellcheck disable=SC1091
  source "$ROOT/env.sh"
elif [ "${DRY_RUN:-0}" = 1 ] && [ -f "$ROOT/env.sh.example" ]; then
  # shellcheck disable=SC1091
  source "$ROOT/env.sh.example"
else
  echo "Missing env.sh. Run: cp env.sh.example env.sh and edit it." >&2
  exit 1
fi

: "${MIRROR_DIR:=$ROOT/mirror-data}"
: "${MODE:=direct}"
: "${OPERAND_IMAGE:=}"
: "${MANAGE_CRC:=1}"   # 1 = 00 starts and 99 stops OpenShift Local (crc); 0 = leave the cluster alone

# OpenShift Local helpers.
crc_running() {
  [ "$(crc status -o json 2>/dev/null | jq -r '.openshiftStatus // empty')" = "Running" ]
}

# Log in as kubeadmin using the credentials crc reports (no password is stored in this repo).
crc_login() {
  local pw
  pw="$(crc console --credentials | sed -n 's/.*-u kubeadmin -p \([^ ]*\) .*/\1/p')"
  oc login -u kubeadmin -p "$pw" https://api.crc.testing:6443 --insecure-skip-tls-verify=true >/dev/null
  oc whoami --show-server
}

# Container CLI: docker or podman, whichever is installed.
if command -v podman >/dev/null 2>&1; then CTR=podman; else CTR=docker; fi
export CTR

B=$'\033[1m'; BLUE=$'\033[1;34m'; GRN=$'\033[1;32m'; DIM=$'\033[2m'; RST=$'\033[0m'

# ONLY=<step id> (e.g. ONLY=01b) runs just that section of a script. step/say/note/run/poll/show_file
# do nothing outside it; plain shell code (mkdir, writing files) still runs, so a section can stand alone.
# GUI=1 (set by the web UI) hides `say`, because the UI shows that text next to the Run button.
CUR=""
in_scope() { [ -z "${ONLY:-}" ] || [ "$CUR" = "$ONLY" ]; }

step() { CUR="$1"; in_scope || return 0; printf '\n%s== Step %s: %s%s\n' "$BLUE" "$1" "$2" "$RST"; }
say()  { in_scope || return 0; [ "${GUI:-0}" = 1 ] && return 0; printf '%s%s%s\n' "$DIM" "$*" "$RST"; }
# note: like say, but for text that depends on the run (a result, a condition). Always shown.
note() { in_scope || return 0; printf '%s%s%s\n' "$DIM" "$*" "$RST"; }

pause() { [ "${AUTO:-0}" = 1 ] || read -r -p "${DIM}[Enter to run]${RST} " _; }

# run '<command string>': show it, wait, execute (unless DRY_RUN=1).
# The string is shown unexpanded, so secrets in $VARS are never printed.
run() {
  in_scope || return 0
  printf '%s$ %s%s\n' "$GRN" "$1" "$RST"
  pause
  if [ "${DRY_RUN:-0}" = 1 ]; then
    note "(dry run, not executed)"
  else
    eval "$1"
  fi
}

# show_file <path>: display a generated file.
show_file() {
  in_scope || return 0
  printf '%s--- %s%s\n' "$DIM" "${1#"$ROOT"/}" "$RST"
  cat "$1"
  printf '%s---%s\n' "$DIM" "$RST"
  [ "${AUTO:-0}" = 1 ] || read -r -p "${DIM}[Enter to continue]${RST} " _
}

# poll '<condition>' <tries> <sleep-seconds>: wait for a shell condition.
poll() {
  in_scope || return 0
  [ "${DRY_RUN:-0}" = 1 ] && { note "(dry run, would wait for: $1)"; return 0; }
  local i
  for ((i = 0; i < $2; i++)); do
    if eval "$1"; then return 0; fi
    sleep "$3"
  done
  echo "Timed out waiting for: $1" >&2
  return 1
}

# What the mirror setup added to the cluster, found by pointing at $MIRROR_REGISTRY so nothing else is touched.
# mirror_resources: IDMS/ITMS as kind/name.  mirror_catalogsources: CatalogSources whose image lives in the mirror.
mirror_resources() {
  oc get imagedigestmirrorset,imagetagmirrorset -o json 2>/dev/null | jq -r --arg m "$MIRROR_REGISTRY" \
    '.items[] | select([.spec.imageDigestMirrors[]?.mirrors[]?, .spec.imageTagMirrors[]?.mirrors[]?] | any(startswith($m))) | (.kind | ascii_downcase) + "/" + .metadata.name'
}
mirror_catalogsources() {
  oc get catalogsource -n openshift-marketplace -o json 2>/dev/null | jq -r --arg m "$MIRROR_REGISTRY" \
    '.items[] | select((.spec.image // "") | startswith($m)) | .metadata.name'
}

# Architecture of the cluster nodes (arm64 on Apple silicon, amd64 otherwise). The rewritten catalog image is built for it.
cluster_arch() {
  oc get nodes -o jsonpath='{.items[0].status.nodeInfo.architecture}' 2>/dev/null
}

# Name of the CatalogSource that serves the rewritten catalog (step 10).
REWRITTEN_CS="cs-rewritten-catalog"
