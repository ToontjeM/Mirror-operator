#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

step 99 "Deprovision (reset the cluster for the next run)"
say "Removes the demo Postgres cluster and operator, and re-enables the default catalogs."
say "It leaves the IDMS/ITMS, the mirrored CatalogSource and the in-cluster mirror registry in place."

run 'oc delete cluster pg-demo -n pg-demo --ignore-not-found; oc delete namespace pg-demo --ignore-not-found'
run 'oc delete subscription "$PACKAGE" -n openshift-operators --ignore-not-found'
run 'oc delete csv -n openshift-operators -l "operators.coreos.com/${PACKAGE}.openshift-operators" --ignore-not-found'
run 'oc patch OperatorHub cluster --type merge -p "{\"spec\":{\"disableAllDefaultSources\":false}}"'
