#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

step 99 "Deprovision (reset the cluster, then stop OpenShift Local)"
say "Removes the demo Postgres cluster and operator, and re-enables the default catalogs."
say "It leaves the IDMS/ITMS, the mirrored CatalogSource and the in-cluster mirror registry in place."

if [ "$MANAGE_CRC" = 1 ] && [ "${DRY_RUN:-0}" != 1 ] && ! crc_running; then
  say "OpenShift Local is not running, so there is nothing to remove or stop."
  exit 0
fi

run 'oc delete cluster pg-demo -n pg-demo --ignore-not-found; oc delete namespace pg-demo --ignore-not-found'
run 'oc delete subscription "$PACKAGE" -n openshift-operators --ignore-not-found'
run 'oc delete csv -n openshift-operators -l "operators.coreos.com/${PACKAGE}.openshift-operators" --ignore-not-found'
run 'oc patch OperatorHub cluster --type merge -p "{\"spec\":{\"disableAllDefaultSources\":false}}"'

if [ "$MANAGE_CRC" = 1 ]; then
  step 99b "Stop OpenShift Local"
  say "Frees the 10 CPUs and 16 GB of RAM the VM holds. Cluster state stays on disk for the next 'crc start'."
  say "If the mirror registry comes back empty after a restart, re-run ./05-mirror.sh."
  run 'crc stop'
fi
