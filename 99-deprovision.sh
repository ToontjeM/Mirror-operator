#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

step 99 "Deprovision (back to a fresh start, then stop OpenShift Local)"
say "Removes the demo Postgres cluster and operator, undoes the mirror configuration on the cluster, empties the"
say "mirror registry and stops OpenShift Local. After this every step starts as 'to do' again."

if [ "$MANAGE_CRC" = 1 ] && [ "${DRY_RUN:-0}" != 1 ] && ! crc_running; then
  note "OpenShift Local is not running, so there is nothing to remove or stop."
  exit 0
fi

step 99a "Remove the Postgres cluster and the operator"
say "Deletes the demo Cluster and its namespace, then the Subscription and the operator's CSV."
run 'oc delete cluster pg-demo -n pg-demo --ignore-not-found; oc delete namespace pg-demo --ignore-not-found; oc delete namespace pg-locked --ignore-not-found'
run 'oc delete subscription "$PACKAGE" -n openshift-operators --ignore-not-found'
run 'oc delete csv -n openshift-operators -l "operators.coreos.com/${PACKAGE}.openshift-operators" --ignore-not-found'

step 99b "Undo the mirror configuration"
say "Removes the IDMS/ITMS and the CatalogSource that point at the mirror, takes the mirror login out of the cluster pull secret"
say "turns the default catalogs back on and removes the allowedRegistries lock from step 11. Only objects that point at \$MIRROR_REGISTRY are touched."
run 'for r in $(mirror_resources); do oc delete "$r" --ignore-not-found; done'
run 'for c in $(mirror_catalogsources); do oc delete catalogsource "$c" -n openshift-marketplace --ignore-not-found; done'
run 'oc get secret/pull-secret -n openshift-config --template="{{index .data \".dockerconfigjson\" | base64decode}}" | jq --arg r "$MIRROR_REGISTRY" "del(.auths[\$r])" > "$GEN/pull-secret.json"'
run 'oc set data secret/pull-secret -n openshift-config --from-file=.dockerconfigjson="$GEN/pull-secret.json"'
run 'oc patch OperatorHub cluster --type merge -p "{\"spec\":{\"disableAllDefaultSources\":false}}"'
run 'oc patch image.config.openshift.io/cluster --type merge -p "{\"spec\":{\"registrySources\":{\"allowedRegistries\":null}}}"'

step 99c "Empty the mirror registry"
say "The registry keeps its images in an emptyDir, so restarting its pod empties it. The registry, its route and its login stay,"
say "so you can mirror again without redoing step 01."
run 'if oc get deploy/mirror-registry -n mirror-registry -o name >/dev/null 2>&1; then oc rollout restart deploy/mirror-registry -n mirror-registry && oc rollout status deploy/mirror-registry -n mirror-registry --timeout=120s; else echo "no mirror registry to empty"; fi'

step 99d "Remove the files this run generated"
say "Clears generated/ (ImageSetConfiguration, credentials, manifests), oc-mirror's working-dir and the disk-mode archive,"
say "the same clean slate step 00a makes. oc-mirror's image cache (~/.oc-mirror) stays, so mirroring again is still fast."
run 'rm -rf "${GEN:?}"/* "${MIRROR_DIR:?}/working-dir" "${MIRROR_DIR:?}"/mirror_*.tar'

if [ "$MANAGE_CRC" = 1 ]; then
  step 99e "Stop OpenShift Local"
  say "Frees the 10 CPUs and 16 GB of RAM the VM holds. Cluster state stays on disk for the next 'crc start'."
  run 'crc stop'
fi
