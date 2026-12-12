#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

step 03 "Find the package and channel"
say "A catalog image answers 'what versions exist?'. Confirm the package name and channels"
say "before we write the ImageSetConfiguration. Do not trust the defaults in env.sh blindly."

say "Option A: cluster has the default catalogs (connected):"
run 'oc get packagemanifest "$PACKAGE" -n openshift-marketplace -o jsonpath="{range .status.channels[*]}{.name}{\"\t\"}{.currentCSV}{\"\n\"}{end}"'

say "Option B: render the catalog image directly (no cluster needed)."
say "opm on macOS wants a containers policy.json; we give it one in generated/ instead of touching ~/.config."
mkdir -p "$GEN/xdg/containers"
echo '{"default":[{"type":"insecureAcceptAnything"}]}' > "$GEN/xdg/containers/policy.json"
run 'XDG_CONFIG_HOME="$GEN/xdg" DOCKER_CONFIG="$GEN/docker" opm render "registry.redhat.io/redhat/certified-operator-index:v${OCP_MINOR}" | jq -r "select(.schema==\"olm.channel\" and .package==\"$PACKAGE\") | .name"'
say "Set CHANNEL in env.sh to the channel you want, then continue."
