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
| 10 | `10-rewrite.sh` | optional: rewrite the catalog and its bundles so no image is named after EDB, publish it to the mirror and install the operator from it |
| 11 | `11-lockdown.sh` | optional proof: set `allowedRegistries` to the mirror only (EDB left out), run Postgres, show an EDB-named image is refused |
| 99 | `99-deprovision.sh` | back to a fresh start: remove the operator + Postgres cluster, undo the mirror config (IDMS/ITMS, CatalogSource, pull-secret entry, default catalogs), empty the mirror registry, clear the generated files and the archive, stop OpenShift Local |

`00-provision.sh` first clears `generated/` and `mirror-data/working-dir` and the disk-mode archive `mirror-data/mirror_*.tar` (logs, ImageSetConfiguration, cluster-resources from the previous run); oc-mirror's image cache in `~/.oc-mirror` is kept.

After `99-deprovision.sh` the steps from 05 on are "to do" again. The registry itself (step 01b-01d: the pod, its route and login,
the insecure-registry setting) is kept, only its content is emptied, so re-run step 05 but not 01.

`00-provision.sh` runs `crc start` when OpenShift Local is not running, and `99-deprovision.sh` ends with
`crc stop`. Set `MANAGE_CRC=0` (e.g. `MANAGE_CRC=0 ./run-demo.sh`) to leave the cluster alone when targeting
any other OpenShift cluster.

## Web UI

```bash
./ui.sh                       # http://localhost:8096  (UI_PORT to change)
./ui-stop.sh                  # stop it again
```

![Mirror the EDB Operator UI](images/ui.png)

A Flask UI (EDB Blue Coal style) on top of the same scripts. Each script is shown as its separate steps (01a, 01b, ...):
a short description, only the commands that matter (conditions, loops and file plumbing stay hidden) and a **Run**
button per step. Output streams into the Output pane. **Run step** runs a whole script, **Run 00-09** the whole demo.
Other options: **Dry run** and **Stop**. Extra tabs show live cluster status, the generated files and the
`env.sh` settings (editable, secrets masked, `MODE` is a drop-down). The UI runs steps with `AUTO=1`, so there are no Enter prompts.
It runs on the host, not in Docker, because the scripts need `crc`, `oc`, `oc-mirror` and `podman`/`docker`.

The **Intro** page (the first entry in the left navigation, and the landing page) explains what the demo does, what each panel is for, and why
there is a Network traffic panel.

Every step shows where it stands, like in the cnpg demo: **done** (a green dot: the cluster, the mirror registry or a file
confirms it, so it survives a reload), **to do**, or **ran** (a hollow ring: you ran it in this page, nothing verifies it, used for
steps like discovery and verification). A **Run** button is greyed out when what the step needs is missing: hover it to see what
(for example "06b Apply them to the cluster is not done yet", or an empty `EDB_SUBSCRIPTION_TOKEN`). **Run step**, **Run from here**
and **Run 00-09** only count what is missing that no earlier step in the same run will provide. A dry run is never blocked.
The checks are read-only (`oc get`, a registry `_catalog` call, file tests) and live in `app/state.py`, including the list of
what each step needs.

The UI is generated from the scripts (`step`, `say`, `run`, `poll` and `show_file` lines), so there is one source of truth.
To run one step from the command line: `ONLY=01b bash 01-registry.sh`.

### Network traffic: does the cluster still talk to the EDB registry?

The **Network traffic** tab answers that with evidence, from two vantage points. Both are passive.

- **Cluster**: a small observer (`app/netcap_vm.py`) runs *inside the OpenShift Local VM*, started over ssh with the crc key.
  It reports every DNS lookup, TLS server name (SNI) and new TCP connection that leaves the node. Pods are included, because
  OVN source-NATs them out through the same interface. The big number at the top is how many of those were an EDB hostname
  (`enterprisedb.com`, `enterprisedb.io`, `edb.com`) since the observer started. After step 05 it should stay at 0: the node
  pulls the operator and Postgres images from the mirror registry (`api.crc.testing`), which shows up as internal.
- **This machine**: during steps 03 and 05 `opm` and `oc-mirror` are sent through a logging proxy inside the UI (it only
  tunnels and records the hostname, it does not open the TLS). That is where `docker.enterprisedb.com` and `registry.redhat.io`
  appear, and that is the point: mirroring reads from the source once, nothing else does.

**Test the observer** makes the VM fetch `https://example.com`, so you can show that the observer is not blind. **Clear** starts
a fresh window. The observer only sees traffic from the moment it runs, so start the UI before `crc start` to cover the whole demo.
RHCOS has no `tcpdump`, hence the Python observer (the VM ships `python3`). The observer stops when the UI stops (`./ui-stop.sh`).

### Clusters that restrict registries (`allowedRegistries`)

oc-mirror leaves the original image names (`docker.enterprisedb.com/...`) inside the catalog and the bundles and relies on the IDMS/ITMS to redirect
the pull. A node checks the **name** it is asked to pull, for example against `allowedRegistries`, not where the bytes come from. So on a cluster that
only allows its own registries the pull is rejected (`Source image rejected: ... is rejected by policy`) unless `docker.enterprisedb.com` is allowed,
even though the bytes come from the mirror and the node does not contact EDB.

Two optional steps show a way around it:

- **10** rewrites the mirrored catalog and each bundle image so they name the mirror instead of the source registry (`tools/rewrite_catalog.py`),
  publishes the result as a second catalog and installs the operator from it. Digests are preserved, so it is the same operator image under a new name.
- **11** sets `allowedRegistries` to the mirror (plus the platform's own registries, no EDB), runs a Postgres cluster whose images are all named after the
  mirror, and shows that the same operator image under its EDB name is refused, the customer's error, without contacting EDB. It removes the lock again at the end.

Not verified: that EDB supports a modified bundle. Ask EDB before using this outside a demo. The Postgres operand image must also be named after the
mirror (`spec.imageName`, step 11 does this), because the operator's built-in default would name EDB.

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
