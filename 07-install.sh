#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

CS="${CATALOG_SOURCE:-$(cat "$GEN/catalogsource-name" 2>/dev/null || true)}"
[ -n "$CS" ] || { echo "CatalogSource name unknown. Run step 06 or set CATALOG_SOURCE." >&2; exit 1; }

step 07 "Install the operator from the mirrored catalog"
say "A Subscription says WHAT we want (package + channel + which catalog)."
say "OLM then resolves it, creates an InstallPlan, applies the CSV and starts the operator Deployment."

step 07a "Create the Subscription"
cat > "$GEN/subscription.yaml" <<EOT
apiVersion: operators.coreos.com/v1alpha1
kind: Subscription
metadata:
  name: ${PACKAGE}
  namespace: openshift-operators
spec:
  channel: ${CHANNEL}
  name: ${PACKAGE}
  source: ${CS}
  sourceNamespace: openshift-marketplace
  installPlanApproval: Automatic
EOT
show_file "$GEN/subscription.yaml"
run 'oc apply -f "$GEN/subscription.yaml"'

step 07b "Wait for OLM to install it"
say "OLM creates the InstallPlan, then the CSV. We wait for the CSV to reach Succeeded."
say "The pod spec still names the original registry. IDMS redirects the pull at the node (see step 09)."
run 'oc get installplan -n openshift-operators'
poll 'oc get csv -n openshift-operators 2>/dev/null | grep -q "cloud-native-postgresql.*Succeeded"' 60 5
run 'oc get csv,pods -n openshift-operators'
