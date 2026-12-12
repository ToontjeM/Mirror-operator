#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

step 09 "Prove the images came from the mirror"
say "The pod spec names the original registries, but the node pulled from your registry."
say "IDMS/ITMS did the rewrite; the digest is identical, so integrity is preserved."

run 'oc get imagedigestmirrorset -o yaml | grep -E "source:|- " | head -40'
say "What the pods run:"
run 'oc get pods -n openshift-operators -o jsonpath="{range .items[*]}{.metadata.name}{\"\t\"}{.status.containerStatuses[*].image}{\"\n\"}{end}"'
run 'oc get pods -n pg-demo -o jsonpath="{range .items[*]}{.metadata.name}{\"\t\"}{.status.containerStatuses[*].imageID}{\"\n\"}{end}"'

say "Node-level view of the redirect (registries.conf rendered by the MCO):"
run 'NODE=$(oc get nodes -o name | head -1); oc debug "$NODE" -q -- chroot /host grep -B1 -A4 "$MIRROR_REGISTRY" /etc/containers/registries.conf | head -30'

say "Proof from the registry side: it logged the pulls the node made (GET of manifests/blobs)."
run 'oc logs deploy/mirror-registry -n mirror-registry | grep -E "GET /v2/(k8s|enterprisedb)/.*/(manifests|blobs)" | tail -6'
