#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

CR="$MIRROR_DIR/working-dir/cluster-resources"

step 06a "Show what oc-mirror generated"
say "IDMS redirects digest pulls (the operator image). ITMS redirects tag pulls (catalog, operand)."
say "The CatalogSource points OLM at the mirrored index image."
# cc-*.yaml is the OLM v1 ClusterCatalog; classic OLM (Subscription) uses cs-*.yaml. Apply the classic set.
FILES=$(ls "$CR"/idms-*.yaml "$CR"/itms-*.yaml "$CR"/cs-*.yaml 2>/dev/null || true)
if [ -n "$FILES" ]; then
  for f in $FILES; do show_file "$f"; done
else
  note "(no cluster-resources yet; run step 05 first)"
fi

step 06b "Apply them to the cluster"
run 'for f in $FILES; do oc apply -f "$f"; done'
run 'oc get imagedigestmirrorset,imagetagmirrorset'
run 'oc get catalogsource -n openshift-marketplace'

# Remember the generated CatalogSource name for step 07.
if ls "$CR"/cs-*.yaml >/dev/null 2>&1; then
  awk '/^kind: CatalogSource/{f=1} f&&/^  name:/{print $2; exit}' "$CR"/cs-*.yaml > "$GEN/catalogsource-name"
  note "CatalogSource name: $(cat "$GEN/catalogsource-name")"
fi

step 06c "Wait for the nodes to pick up the registries.conf change"
say "The Machine Config Operator renders IDMS/ITMS into /etc/containers/registries.conf."
run 'oc get mcp'

step 06d "Give the nodes credentials for the mirror"
say "Nodes pull through the cluster global pull secret, so add the mirror login to it."
run 'oc get secret/pull-secret -n openshift-config --template="{{index .data \".dockerconfigjson\" | base64decode}}" > "$GEN/pull-secret.json"'
run 'oc registry login --registry="$MIRROR_REGISTRY" --auth-basic="$MIRROR_USER:$MIRROR_PASSWORD" --to="$GEN/pull-secret.json"'
run 'oc set data secret/pull-secret -n openshift-config --from-file=.dockerconfigjson="$GEN/pull-secret.json"'
say "Private CA on the registry? Add it via image.config.openshift.io/cluster additionalTrustedCA."

step 06e "Disable the default catalogs"
say "Now OperatorHub only offers what we mirrored. This is the visible 'air-gapped' moment."
run 'oc patch OperatorHub cluster --type merge -p "{\"spec\":{\"disableAllDefaultSources\":true}}"'
run 'oc get catalogsource -n openshift-marketplace'
