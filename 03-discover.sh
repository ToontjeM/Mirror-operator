#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

step 03 "Find the package and channel"
say "A catalog image answers 'what versions exist?'. Confirm the package name and channels"
say "before we write the ImageSetConfiguration. Do not trust the defaults in env.sh blindly."

step 03a "Ask the cluster (connected)"
say "If the cluster still has the default catalogs, the PackageManifest lists the channels directly."
run 'oc get packagemanifest "$PACKAGE" -n openshift-marketplace -o jsonpath="{range .status.channels[*]}{.name}{\"\t\"}{.currentCSV}{\"\n\"}{end}"'

step 03b "Render the catalog image (no cluster needed)"
say "opm reads the catalog image directly. On macOS it wants a containers policy.json; we give it one in generated/"
say "instead of touching ~/.config."
mkdir -p "$GEN/xdg/containers"
echo '{"default":[{"type":"insecureAcceptAnything"}]}' > "$GEN/xdg/containers/policy.json"
run 'XDG_CONFIG_HOME="$GEN/xdg" DOCKER_CONFIG="$GEN/docker" opm render "registry.redhat.io/redhat/certified-operator-index:v${OCP_MINOR}" | jq -r "select(.schema==\"olm.channel\" and .package==\"$PACKAGE\") | .name"'
