#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

step 01 "Start the private (mirror) registry"
say "A plain OCI registry stands in for Quay / the mirror registry for OpenShift."
say "It has to be reachable from this workstation AND from the cluster node under ONE hostname,"
say "because oc-mirror bakes that hostname into the IDMS and CatalogSource it generates."
say ""
say "OpenShift Local cannot reach services on the Mac (host.crc.testing is not routable from the VM),"
say "so the registry runs inside the cluster and is published through the router:"
say "  Mac  -> 127.0.0.1:80 -> CRC port forward -> router -> registry"
say "  node -> api.crc.testing (the VM itself) :80 -> router -> registry"
say "api.crc.testing is used because it resolves on both sides (Mac /etc/hosts and the VM's DNS)."

mkdir -p "$GEN/registry"

step 01a "htpasswd credentials"
run '$CTR run --rm --entrypoint htpasswd httpd:2 -Bbn "$MIRROR_USER" "$MIRROR_PASSWORD" > "$GEN/registry/htpasswd"'

cat > "$GEN/registry/registry.yaml" <<'EOF'
apiVersion: apps/v1
kind: Deployment
metadata:
  name: mirror-registry
  namespace: mirror-registry
spec:
  replicas: 1
  strategy: {type: Recreate}
  selector: {matchLabels: {app: mirror-registry}}
  template:
    metadata: {labels: {app: mirror-registry}}
    spec:
      containers:
      - name: registry
        image: docker.io/library/registry:2
        ports: [{containerPort: 5000}]
        env:
        - {name: REGISTRY_AUTH, value: htpasswd}
        - {name: REGISTRY_AUTH_HTPASSWD_REALM, value: mirror}
        - {name: REGISTRY_AUTH_HTPASSWD_PATH, value: /auth/htpasswd}
        - {name: REGISTRY_STORAGE_DELETE_ENABLED, value: "true"}
        volumeMounts:
        - {name: auth, mountPath: /auth, readOnly: true}
        - {name: data, mountPath: /var/lib/registry}
      volumes:
      - name: auth
        secret: {secretName: registry-htpasswd}
      - name: data
        emptyDir: {}   # demo only: re-run step 05 if the pod is ever recreated
---
apiVersion: v1
kind: Service
metadata:
  name: mirror-registry
  namespace: mirror-registry
spec:
  selector: {app: mirror-registry}
  ports: [{port: 5000, targetPort: 5000}]
---
apiVersion: route.openshift.io/v1
kind: Route
metadata:
  name: mirror-registry
  namespace: mirror-registry
  annotations:
    haproxy.router.openshift.io/timeout: 15m   # large layer uploads
spec:
  host: api.crc.testing        # no TLS: plain HTTP on port 80
  to: {kind: Service, name: mirror-registry}
  port: {targetPort: 5000}
EOF

step 01b "Deploy it"
run 'oc create namespace mirror-registry --dry-run=client -o yaml | oc apply -f -'
run 'oc create secret generic registry-htpasswd -n mirror-registry --from-file=htpasswd="$GEN/registry/htpasswd" --dry-run=client -o yaml | oc apply -f -'
show_file "$GEN/registry/registry.yaml"
run 'oc apply -f "$GEN/registry/registry.yaml"'
run 'oc rollout status deploy/mirror-registry -n mirror-registry --timeout=300s'

step 01c "Check it from the workstation"
say "(the router needs a moment to pick up the new route)"
poll 'curl -sf -u "$MIRROR_USER:$MIRROR_PASSWORD" "http://$MIRROR_REGISTRY/v2/" >/dev/null' 30 2
run 'curl -s -u "$MIRROR_USER:$MIRROR_PASSWORD" "http://$MIRROR_REGISTRY/v2/_catalog"'

step 01d "Allow the plain-HTTP registry on the nodes"
say "This demo registry speaks plain HTTP. Without insecureRegistries the nodes refuse to pull."
say "A real mirror registry would use TLS and additionalTrustedCA."
run 'oc patch image.config.openshift.io/cluster --type merge -p "{\"spec\":{\"registrySources\":{\"insecureRegistries\":[\"$MIRROR_REGISTRY\"]}}}"'
