#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

step 04 "Write the ImageSetConfiguration"
say "This file tells oc-mirror v2 WHAT to copy: one package from the certified catalog,"
say "filtered to the channels in \$CHANNELS (each contributes its head version), plus any images"
say "the bundle does not list (operand images)."

ISC="$GEN/imageset-config.yaml"
cat > "$ISC" <<EOF
kind: ImageSetConfiguration
apiVersion: mirror.openshift.io/v2alpha1
mirror:
  operators:
  - catalog: registry.redhat.io/redhat/certified-operator-index:v${OCP_MINOR}
    packages:
    - name: ${PACKAGE}
      defaultChannel: ${CHANNEL}   # the catalog's default is 'fast'; filtering it out requires a new default
      channels:
EOF
# One entry per channel; each contributes its head version.
for c in ${CHANNELS:-$CHANNEL}; do echo "      - name: $c" >> "$ISC"; done

if [ -n "$OPERAND_IMAGE" ]; then
  cat >> "$ISC" <<EOF
  additionalImages:
  - name: ${OPERAND_IMAGE}
EOF
fi

show_file "$ISC"
say "v2 has no storageConfig. Incremental state lives in the working-dir and local cache."
