#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

step 02 "Registry credentials"
say "oc-mirror reads ONE merged auth file. We build it from three sources, in generated/ (git-ignored),"
say "so your own docker/podman login state is left alone:"
say "  Red Hat pull secret      -> registry.redhat.io, registry.connect.redhat.com"
say "  EDB subscription token   -> docker.enterprisedb.com (user 'k8s')"
say "  mirror registry login    -> \$MIRROR_REGISTRY (the destination)"

make_auth() {
  mkdir -p "$GEN/docker"
  local edb mir
  edb="$(printf 'k8s:%s' "$EDB_SUBSCRIPTION_TOKEN" | base64 | tr -d '\n')"
  mir="$(printf '%s:%s' "$MIRROR_USER" "$MIRROR_PASSWORD" | base64 | tr -d '\n')"
  jq --arg edb "$edb" --arg mir "$mir" --arg reg "$MIRROR_REGISTRY" \
    '{auths: (.auths + {"docker.enterprisedb.com": {auth: $edb}, ($reg): {auth: $mir}})}' \
    "$RH_PULL_SECRET" > "$GEN/auth.json"
  chmod 600 "$GEN/auth.json"
  cp "$GEN/auth.json" "$GEN/docker/config.json"   # same file, for tools that only read DOCKER_CONFIG (opm)
}

run 'make_auth'
say "Registries now in the auth file (secrets are not shown):"
run 'jq -r ".auths | keys[]" "$GEN/auth.json"'
say "Note: the operator image in the certified bundle may live on registry.connect.redhat.com."
