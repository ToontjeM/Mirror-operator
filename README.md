# Mirror-operator

Mirror the EDB operator to a local OpenShift repo.

Step-by-step demo: mirror the **EDB Postgres for Kubernetes** (CloudNativePG) operator into a
private registry with **oc-mirror v2**, then install it on OpenShift from that mirror via OLM.

```
registry.redhat.io  ┐                       ┌─ IDMS/ITMS  (where do nodes pull from?)
docker.enterprisedb ┼─ oc-mirror v2 ──▶ mirror registry ─┼─ CatalogSource (what versions exist?)
registry.connect... ┘                       └─ Subscription → InstallPlan → CSV → operator → Cluster
```

## Quick start

```bash
cp env.sh.example env.sh      # edit: registry, EDB token, channel
./run-demo.sh                 # presenter mode: shows each command, press Enter to run it
DRY_RUN=1 ./run-demo.sh       # rehearse with no cluster
AUTO=1 ./run-demo.sh 04 06    # run steps 04-06 without pausing
```

| Step | Script | What it shows |
|------|--------|---------------|
| 00 | `00-provision.sh` | start OpenShift Local if needed, log in, check tools |
| 01 | `01-registry.sh` | start the private mirror registry |
| 02 | `02-login.sh` | credentials for Red Hat, EDB and the mirror |
| 03 | `03-discover.sh` | find package + channel in the catalog |
| 04 | `04-imageset.sh` | write the `ImageSetConfiguration` |
| 05 | `05-mirror.sh` | `oc-mirror --v2` (direct, or via disk with `MODE=disk`) |
| 06 | `06-apply.sh` | apply IDMS/ITMS/CatalogSource, pull secret, disable default catalogs |
| 07 | `07-install.sh` | `Subscription` → CSV Succeeded |
| 08 | `08-deploy-cluster.sh` | create a Postgres `Cluster` |
| 09 | `09-verify.sh` | prove images came from the mirror |
| 99 | `99-deprovision.sh` | remove the demo operator + Postgres cluster, then stop OpenShift Local |

`00-provision.sh` first clears `generated/` and `mirror-data/working-dir` (logs, ImageSetConfiguration, cluster-resources from the previous run); the oc-mirror archive and cache are kept.

`00-provision.sh` runs `crc start` when OpenShift Local is not running, and `99-deprovision.sh` ends with
`crc stop`. Set `MANAGE_CRC=0` (e.g. `MANAGE_CRC=0 ./run-demo.sh`) to leave the cluster alone when targeting
any other OpenShift cluster.

## Web UI

```bash
./ui.sh                       # http://localhost:8096  (UI_PORT to change)
./ui-stop.sh                  # stop it again
```

![Mirror the EDB Operator UI](images/ui.png)

A Flask UI (EDB Blue Coal style) on top of the same scripts: pick a step, read its script (commands highlighted),
and run one step, a range or everything with streamed output. Options: **Dry run**, **MODE** (direct/disk) and **Stop**.
Extra tabs show live cluster status, the generated files (ImageSetConfiguration, Subscription, IDMS/ITMS, ...)
and the effective `env.sh` settings (secrets masked). The UI runs steps with `AUTO=1`, so there are no Enter prompts.
It runs on the host, not in Docker, because the scripts need `crc`, `oc`, `oc-mirror` and `podman`/`docker`.

## Things to confirm (not verified against a live EDB catalog)

- Package `cloud-native-postgresql`, channel `stable` (several channels are mirrored at once via `CHANNELS`), and the `k` login user: step 03 checks the catalog.
- The Postgres operand image is NOT in the bundle's `relatedImages`. The operator's default
  (`docker.enterprisedb.com/k8s/postgresql:<tag>`, seen on the pod of a fresh `Cluster`) is pulled by
  **tag**, so it must be added via `OPERAND_IMAGE` (`additionalImages`) and is redirected by the ITMS,
  not the IDMS. Without it the Postgres pod sits in `Init:ImagePullBackOff`. Re-check the tag after
  an operator upgrade: it changes with the operator version.
- oc-mirror v2 flags: check `oc-mirror --help` for your version (v2 is GA from OCP 4.18).

## Pitfalls

- Catalog tag `v4.XX` must match the cluster minor version.
- Operand images missing from the mirror: operator installs, Postgres pods sit in `ImagePullBackOff`.
- IDMS is digest-only; tag pulls need the ITMS.
- Don't mix ImageContentSourcePolicy with IDMS.

## OpenShift Local (CRC) notes

- Single node, so the demo cluster uses `instances: 1`.
- The registry must be reachable from the CRC VM under the hostname in `MIRROR_REGISTRY`
  (it is baked into the generated IDMS/ITMS). The demo registry is plain HTTP, so step 01
  adds it to `insecureRegistries`.
