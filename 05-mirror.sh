#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

ISC="$GEN/imageset-config.yaml"
[ -f "$ISC" ] || { echo "Run ./04-imageset.sh first." >&2; exit 1; }
mkdir -p "$MIRROR_DIR"

# The demo registry is plain HTTP; oc-mirror needs --dest-tls-verify=false for that.

if [ "$MODE" = "disk" ]; then
  step 05a "Mirror to disk (connected side)"
  say "Pulls the catalog, filtered bundles and images into an archive. Carry it across the air gap."
  run 'oc-mirror --v2 -c "$GEN/imageset-config.yaml" --authfile "$GEN/auth.json" "file://$MIRROR_DIR"'

  step 05b "Push from disk to the private registry"
  say "Run this from a host that can reach the mirror registry."
  run 'oc-mirror --v2 -c "$GEN/imageset-config.yaml" --from "file://$MIRROR_DIR" --authfile "$GEN/auth.json" --dest-tls-verify=false "docker://$MIRROR_REGISTRY"'
else
  step 05 "Mirror directly to the private registry (mirror-to-mirror)"
  say "One hop: source registries -> your registry. The workspace keeps the generated cluster resources."
  run 'oc-mirror --v2 -c "$GEN/imageset-config.yaml" --workspace "file://$MIRROR_DIR" --authfile "$GEN/auth.json" --dest-tls-verify=false "docker://$MIRROR_REGISTRY"'
fi

say "If oc-mirror complains about missing signatures on registry.connect.redhat.com content,"
say "that is a known gap for certified content. See 'oc-mirror --help' for the secure-policy flag."
run 'ls -1 "$MIRROR_DIR/working-dir/cluster-resources/"'
