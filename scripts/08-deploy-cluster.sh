#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

step 08 "Deploy a Postgres cluster using the operator"
say "The operator watches Cluster resources and creates the Postgres pods. These use the OPERAND image,"
say "which must also be in the mirror, otherwise the pods sit in ImagePullBackOff."

{
  cat <<EOF
apiVersion: postgresql.k8s.enterprisedb.io/v1
kind: Cluster
metadata:
  name: pg-demo
  namespace: pg-demo
spec:
  instances: 1
EOF
  [ -n "$OPERAND_IMAGE" ] && echo "  imageName: ${OPERAND_IMAGE}"
  cat <<EOF
  storage:
    size: 1Gi
EOF
} > "$GEN/cluster.yaml"
show_file "$GEN/cluster.yaml"

run 'oc create namespace pg-demo --dry-run=client -o yaml | oc apply -f -'
run 'oc apply -f "$GEN/cluster.yaml"'
say "Waiting for the instance to come up..."
poll '[ "$(oc get pods -n pg-demo --no-headers 2>/dev/null | grep -c " Running ")" -ge 1 ]' 72 5
run 'oc get cluster,pods -n pg-demo'
