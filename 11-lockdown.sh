#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

CR="$MIRROR_DIR/working-dir/cluster-resources"
# Registries the cluster may pull from once locked. The mirror is the point. The OpenShift internal registry,
# quay.io and registry.redhat.io are the platform's own baseline (Red Hat's documented minimum). EDB is NOT in the list.
ALLOWED="$MIRROR_REGISTRY image-registry.openshift-image-registry.svc:5000 image-registry.openshift-image-registry.svc.cluster.local:5000 quay.io registry.redhat.io"
ALLOWED_JSON=$(printf '%s\n' $ALLOWED | jq -R . | jq -sc .)

step 11 "Lock the cluster to the mirror, without allowing EDB (optional proof)"
say "With allowedRegistries set, a node rejects an image whose NAME is not from an allowed registry, even when the bytes come from the mirror through an IDMS redirect."
say "With the original catalog (steps 05-07) the images are named docker.enterprisedb.com/..., so EDB would have to be allowed."
say "After step 10 they are named after the mirror. Here we lock the cluster to the mirror and run Postgres, with no EDB entry in the list."
say "Run it after step 10. The Machine Config Operator applies the change, which can take a few minutes."

step 11a "Before: the image policy"
say "No allowedRegistries yet, so the cluster may pull from any registry. insecureRegistries is the plain-HTTP mirror from step 01d."
run 'oc get image.config.openshift.io/cluster -o jsonpath="{.spec.registrySources}{\"\n\"}"'

step 11b "Allow only the mirror"
say "allowedRegistries is a policy: it lists where the node may pull from. Anything not listed is rejected."
say "The list holds the mirror and the platform's own registries. docker.enterprisedb.com and registry.connect.redhat.com are not in it."
note "Allowed: $ALLOWED"
run 'oc patch image.config.openshift.io/cluster --type merge -p "{\"spec\":{\"registrySources\":{\"allowedRegistries\":$ALLOWED_JSON}}}"'

step 11c "Wait for the nodes to pick up the policy"
say "The Machine Config Operator writes the list into /etc/containers/policy.json on the node."
poll 'oc debug "$(oc get nodes -o name | head -1)" -q -- chroot /host grep -q "$MIRROR_REGISTRY" /etc/containers/policy.json 2>/dev/null' 60 5
run 'oc get mcp'
say "The registries the node accepts, from policy.json (no EDB entry):"
run 'oc debug "$(oc get nodes -o name | head -1)" -q -- chroot /host cat /etc/containers/policy.json | jq ".transports.docker | keys"'

step 11d "Run Postgres under the lock"
say "A new Postgres cluster, in its own namespace. The operand image is named after the mirror, and so is the operator image it uses"
say "for its init container (step 10 rewrote that). Nothing here is named after EDB, so the lock lets all of it through."
OPERAND_MIRROR="$(python3 "$ROOT/tools/rewrite_catalog.py" name "$OPERAND_IMAGE" --resources "$CR" 2>/dev/null || echo "$OPERAND_IMAGE")"
cat > "$GEN/cluster-locked.yaml" <<EOT
apiVersion: postgresql.k8s.enterprisedb.io/v1
kind: Cluster
metadata:
  name: pg-locked
  namespace: pg-locked
spec:
  instances: 1
  imageName: ${OPERAND_MIRROR}
  storage:
    size: 1Gi
EOT
show_file "$GEN/cluster-locked.yaml"
run 'oc create namespace pg-locked --dry-run=client -o yaml | oc apply -f -'
run 'oc apply -f "$GEN/cluster-locked.yaml"'
poll '[ "$(oc get pods -n pg-locked --no-headers 2>/dev/null | grep -c " Running ")" -ge 1 ]' 72 5
run 'oc get cluster,pods -n pg-locked'
say "Every image the pod uses. None is named after EDB:"
run 'oc get pods -n pg-locked -o jsonpath="{range .items[*]}{.metadata.name}{\"\t\"}{.spec.initContainers[*].image}{\" \"}{.spec.containers[*].image}{\"\n\"}{end}"'

step 11e "Negative control: the same operator image under its EDB name"
say "The operator image is in the mirror, and the IDMS from step 06 still redirects docker.enterprisedb.com to it, so the bytes can come from the mirror."
say "But the pod asks for it by its EDB name, and docker.enterprisedb.com is not allowed. The node refuses, with the error from the customer's cluster."
say "The refusal needs no contact with EDB: open the Network traffic tab, the Cluster table shows no new EDB connection."
say "(An EDB-named image that is NOT in the mirror would make the node ask EDB for its manifest first, and only then refuse it.)"
run 'EDBIMG=$(jq -r "select(.schema==\"olm.bundle\") | .relatedImages[].image | select(startswith(\"docker.enterprisedb.com\"))" "$GEN/rewrite/catalog.json" | tail -1); oc delete pod edb-named-test -n pg-locked --ignore-not-found --wait=true; oc run edb-named-test -n pg-locked --image="$EDBIMG" --image-pull-policy=Always --restart=Never --command -- sleep 60'
poll 'oc get events -n pg-locked --field-selector involvedObject.name=edb-named-test 2>/dev/null | grep -qE "Failed|BackOff"' 36 5
run 'oc get events -n pg-locked --field-selector involvedObject.name=edb-named-test | grep -E "Failed|BackOff" | head -4'
run 'oc delete pod edb-named-test -n pg-locked --ignore-not-found --wait=false'

step 11f "Take the lock off again"
say "Removes allowedRegistries and the test cluster, so the rest of the demo and the next run are not restricted. insecureRegistries stays."
run 'oc delete namespace pg-locked --ignore-not-found'
run 'oc patch image.config.openshift.io/cluster --type merge -p "{\"spec\":{\"registrySources\":{\"allowedRegistries\":null}}}"'
run 'oc get image.config.openshift.io/cluster -o jsonpath="{.spec.registrySources}{\"\n\"}"'
