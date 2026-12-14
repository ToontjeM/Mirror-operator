#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

RW="$GEN/rewrite"
CR="$MIRROR_DIR/working-dir/cluster-resources"
NEWTAG="v${OCP_MINOR}-rewritten"
mkdir -p "$RW"

step 10 "Rewrite the catalog so no image is named after EDB (optional)"
say "Steps 05-07 leave the image names inside the catalog and the bundles as docker.enterprisedb.com/... and rely on the IDMS to redirect"
say "the pull. A node checks the NAME it is asked to pull (for example against allowedRegistries), not where the bytes come from."
say "So a cluster that only allows its own registry still rejects the pull. Here we rewrite the names to the mirror instead,"
say "so the cluster never sees an EDB name. Everything is read from and written to the mirror registry; no EDB registry is contacted."

step 10a "Render the mirrored catalog"
say "opm render prints the catalog as JSON: the package, its channels, and one entry per bundle with the bundle image and its related images."
run 'XDG_CONFIG_HOME="$GEN/xdg" DOCKER_CONFIG="$GEN/docker" opm render --use-http "$MIRROR_REGISTRY/redhat/certified-operator-index:v${OCP_MINOR}" -o json > "$RW/catalog.json"'
say "The bundle images, as the catalog names them:"
run 'jq -r "select(.schema==\"olm.bundle\") | .image" "$RW/catalog.json"'
say "Every registry name in the catalog (the count is how often it appears):"
run 'grep -oE "(docker.enterprisedb.com|registry.connect.redhat.com)/[A-Za-z0-9/_-]+" "$RW/catalog.json" | sort | uniq -c'

step 10b "Rewrite the bundles"
say "The operator image is named inside each bundle image (the CSV), not in the catalog. So each bundle is taken from the mirror,"
say "its manifests get the mirror name instead of the source registry, and it is pushed back to the mirror as a new bundle image."
say "Digests are preserved by the mirror, so the operator image is the same image under its new name."
run 'python3 tools/rewrite_catalog.py bundles --catalog "$RW/catalog.json" --out "$RW/catalog-rewritten.json" --resources "$CR" --authfile "$GEN/auth.json" --workdir "$RW/work"'

step 10c "Check the result"
say "What is left of the source registries in the rewritten catalog. Only text in the bundle's description remains (installation instructions),"
say "no image reference."
run 'grep -oE "(docker.enterprisedb.com|registry.connect.redhat.com)[^ \"\\\\]*" "$RW/catalog-rewritten.json" | sort | uniq -c'
say "The related images (operator and bundles) now:"
run 'jq -r "select(.schema==\"olm.bundle\") | .relatedImages[].image" "$RW/catalog-rewritten.json" | sort -u'

step 10d "Publish the rewritten catalog"
say "The rewritten catalog goes on top of the mirrored catalog image as one new layer, pushed under a new tag."
say "The image is built for the architecture of the cluster nodes."
run 'python3 tools/rewrite_catalog.py catalog --catalog "$RW/catalog-rewritten.json" --src "$MIRROR_REGISTRY/redhat/certified-operator-index:v${OCP_MINOR}" --dst "$MIRROR_REGISTRY/redhat/certified-operator-index:$NEWTAG" --path "configs/$PACKAGE/catalog.json" --arch "$(cluster_arch)" --authfile "$GEN/auth.json" --workdir "$RW/work"'
say "Read it back from the mirror, as the cluster will:"
run 'XDG_CONFIG_HOME="$GEN/xdg" DOCKER_CONFIG="$GEN/docker" opm render --use-http "$MIRROR_REGISTRY/redhat/certified-operator-index:$NEWTAG" -o json | jq -r "select(.schema==\"olm.bundle\") | .image"'

step 10e "Point the cluster at it"
say "A second CatalogSource, for the rewritten catalog. The one from step 06 stays, so you can compare."
cat > "$RW/catalogsource.yaml" <<EOT
apiVersion: operators.coreos.com/v1alpha1
kind: CatalogSource
metadata:
  name: ${REWRITTEN_CS}
  namespace: openshift-marketplace
spec:
  displayName: ${PACKAGE} (rewritten, no EDB names)
  image: ${MIRROR_REGISTRY}/redhat/certified-operator-index:${NEWTAG}
  sourceType: grpc
EOT
show_file "$GEN/rewrite/catalogsource.yaml"
run 'oc apply -f "$RW/catalogsource.yaml"'
poll '[ "$(oc get catalogsource "$REWRITTEN_CS" -n openshift-marketplace -o jsonpath="{.status.connectionState.lastObservedState}" 2>/dev/null)" = READY ]' 36 5
run 'oc get catalogsource -n openshift-marketplace'

step 10f "Install the operator from the rewritten catalog"
say "The current Subscription and operator are removed (the Postgres cluster and its data stay) and installed again from the rewritten catalog."
run 'oc delete subscription "$PACKAGE" -n openshift-operators --ignore-not-found; oc delete csv -n openshift-operators -l "operators.coreos.com/${PACKAGE}.openshift-operators" --ignore-not-found'
cat > "$RW/subscription.yaml" <<EOT
apiVersion: operators.coreos.com/v1alpha1
kind: Subscription
metadata:
  name: ${PACKAGE}
  namespace: openshift-operators
spec:
  channel: ${CHANNEL}
  name: ${PACKAGE}
  source: ${REWRITTEN_CS}
  sourceNamespace: openshift-marketplace
  installPlanApproval: Automatic
EOT
show_file "$GEN/rewrite/subscription.yaml"
run 'oc apply -f "$RW/subscription.yaml"'
poll 'oc get csv -n openshift-operators 2>/dev/null | grep -q "cloud-native-postgresql.*Succeeded"' 60 5
say "The operator pod now names the mirror, not docker.enterprisedb.com:"
run 'oc get pods -n openshift-operators -o jsonpath="{range .items[*]}{.metadata.name}{\"\t\"}{.spec.containers[*].image}{\"\n\"}{end}"'
