"""What is already done, and what each step still needs.

Every probe is a short, read-only check against the cluster, the mirror registry or a file, so the
answer survives a page reload (like the "done" state in the cnpg demo). Steps without a probe
(clean slate, discovery, verification) are only marked "ran" by the page itself.
"""
import json
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GEN = ROOT / "generated"

# step -> list of groups; a group is satisfied when ANY of its steps is done.
NEEDS = {
    "00c": [["00b"]],
    # the demo runs on OpenShift Local, so nothing but step 00 and the reset (99) starts without it
    "01a": [["00b"]], "02": [["00b"]], "04": [["00b"]],
    "01b": [["00b"], ["01a"]], "01c": [["01b"]], "01d": [["00b"]],
    "03a": [["00b"]], "03b": [["00b"], ["02"]],
    "05": [["04"], ["02"], ["01c"]], "05a": [["00b"], ["04"], ["02"]], "05b": [["05a"], ["02"], ["01c"]],
    "06a": [["05", "05b"]], "06b": [["00b"], ["05", "05b"]], "06c": [["00b"], ["06b"]],
    "06d": [["00b"]], "06e": [["00b"]],
    "07a": [["00b"], ["06b"]], "07b": [["07a"]],
    "08a": [["07b"]], "08b": [["08a"]],
    "09a": [["08b"]], "09b": [["08b"]], "09c": [["08b"]], "09d": [["08b"]],
    "10a": [["05", "05b"]], "10b": [["10a"]], "10c": [["10b"]], "10d": [["00b"], ["10b"]], "10e": [["00b"], ["10d"]], "10f": [["00b"], ["10e"]],
    "11a": [["00b"]], "11b": [["00b"], ["10f"]], "11c": [["11b"]], "11d": [["11b"]], "11e": [["00b"], ["11b"]], "11f": [["00b"]],
}

_ENV = 'set -a; source ./env.sh >/dev/null 2>&1; : "${MIRROR_DIR:=$PWD/mirror-data}"; '


def _sh(cmd, env=False, timeout=10):
    try:
        p = subprocess.run(["bash", "-c", (_ENV if env else "") + cmd], cwd=ROOT, capture_output=True, text=True,
                           timeout=timeout, stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout.strip()
    except subprocess.TimeoutExpired:
        return 124, ""


def _ok(cmd, env=False, timeout=10):
    return _sh(cmd, env, timeout)[0] == 0


def _crc_running():
    rc, out = _sh("crc status -o json", timeout=12)
    try:
        return rc == 0 and json.loads(out).get("openshiftStatus") == "Running"
    except ValueError:
        return False


def _catalog():
    """Repositories in the mirror registry, or None when it cannot be reached."""
    rc, out = _sh('curl -sf -m 4 -u "$MIRROR_USER:$MIRROR_PASSWORD" "http://$MIRROR_REGISTRY/v2/_catalog"', env=True, timeout=8)
    try:
        return json.loads(out).get("repositories", []) if rc == 0 else None
    except ValueError:
        return None


def _tools():
    return all(shutil.which(t) for t in ("oc", "oc-mirror", "opm", "jq")) and bool(shutil.which("podman") or shutil.which("docker"))


def _env_needs():
    """Settings that a step cannot do without, with the message to show."""
    rc, out = _sh('[ -f ./env.sh ] && echo env=1; [ -r "$RH_PULL_SECRET" ] && echo pull=1; [ -n "$EDB_SUBSCRIPTION_TOKEN" ] && echo token=1; '
                  '[ -n "$MIRROR_USER" ] && [ -n "$MIRROR_PASSWORD" ] && echo mirror=1; true', env=True)
    have = set(out.split())
    msgs = []
    if "env=1" not in have:
        msgs.append("env.sh is missing: copy env.sh.example to env.sh")
    else:
        if "pull=1" not in have:
            msgs.append("RH_PULL_SECRET in env.sh does not point to a readable Red Hat pull secret")
        if "token=1" not in have:
            msgs.append("EDB_SUBSCRIPTION_TOKEN is empty: set it in env.sh")
        if "mirror=1" not in have:
            msgs.append("MIRROR_USER and MIRROR_PASSWORD must be set in env.sh")
    return {"02": msgs} if msgs else {}


def compute():
    tasks = {
        "crc": _crc_running,
        "login": lambda: _ok("oc whoami --show-server", timeout=8),
        "catalog": _catalog,
        "reg_ready": lambda: _sh("oc get deploy mirror-registry -n mirror-registry -o jsonpath='{.status.readyReplicas}'")[1] == "1",
        "insecure": lambda: _ok('oc get image.config.openshift.io/cluster -o jsonpath=\'{.spec.registrySources.insecureRegistries}\' | grep -qF "$MIRROR_REGISTRY"', env=True),
        "mirrors": lambda: _ok("oc get imagedigestmirrorset,imagetagmirrorset --no-headers 2>/dev/null | grep -q ."),
        "catsrc": lambda: (GEN / "catalogsource-name").is_file() and _ok(f'oc get catalogsource "$(cat {GEN}/catalogsource-name)" -n openshift-marketplace'),
        "pullsecret": lambda: _ok("oc get secret pull-secret -n openshift-config -o jsonpath='{.data.\\.dockerconfigjson}' | base64 -d | jq -e --arg r \"$MIRROR_REGISTRY\" '.auths|has($r)' >/dev/null", env=True),
        "rw_image": lambda: _ok('curl -sf -m 4 -I -u "$MIRROR_USER:$MIRROR_PASSWORD" -H "Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json" "http://$MIRROR_REGISTRY/v2/redhat/certified-operator-index/manifests/v${OCP_MINOR}-rewritten"', env=True, timeout=8),
        "rw_cs": lambda: _ok('oc get catalogsource cs-rewritten-catalog -n openshift-marketplace', timeout=8),
        "rw_sub": lambda: _sh("oc get subscription -n openshift-operators -o jsonpath='{.items[*].spec.source}'")[1].find("cs-rewritten-catalog") >= 0,
        "allowed": lambda: _ok('oc get image.config.openshift.io/cluster -o jsonpath=\'{.spec.registrySources.allowedRegistries}\' | grep -qF "$MIRROR_REGISTRY"', env=True),
        "hub": lambda: _sh("oc get operatorhub cluster -o jsonpath='{.spec.disableAllDefaultSources}'")[1] == "true",
        "sub": lambda: _ok('oc get subscription -n openshift-operators --no-headers -o custom-columns=N:.metadata.name | grep -qF "$PACKAGE"', env=True),
        "csv": lambda: _ok('oc get csv -n openshift-operators --no-headers | grep -F "$PACKAGE" | grep -q Succeeded', env=True),
        "pgcluster": lambda: _ok("oc get cluster.postgresql.k8s.enterprisedb.io pg-demo -n pg-demo -o name"),
        "pgpod": lambda: _ok("oc get pods -n pg-demo --no-headers | grep -q ' Running '"),
        "tar": lambda: _ok('ls "$MIRROR_DIR"/mirror_*.tar', env=True),
        "idms_file": lambda: _ok('ls "$MIRROR_DIR"/working-dir/cluster-resources/idms-*.yaml', env=True),
        "envneeds": _env_needs,
    }
    with ThreadPoolExecutor(8) as ex:
        futs = {k: ex.submit(f) for k, f in tasks.items()}
        r = {k: f.result() for k, f in futs.items()}
    up = r["crc"] and r["login"]          # the cluster answers: cluster-derived steps are known

    def cl(v):
        return bool(v) if up else None    # None = unknown (cluster not reachable)

    repos = r["catalog"]
    # the mirror is only usable when the registry holds the catalog AND oc-mirror's cluster-resources still exist
    mirrored = None if repos is None else ("redhat/certified-operator-index" in repos and r["idms_file"])
    done = {
        "00b": up, "00c": up and _tools(),
        "01a": (GEN / "registry" / "htpasswd").is_file(), "01b": cl(r["reg_ready"]), "01c": repos is not None, "01d": cl(r["insecure"]),
        "02": (GEN / "auth.json").is_file(), "04": (GEN / "imageset-config.yaml").is_file(),
        "05": mirrored, "05a": r["tar"], "05b": mirrored,
        "06b": cl(r["mirrors"] and r["catsrc"]),   # 06c only looks at the machine config pools: nothing to verify, so it is only ever "ran"
        "06d": cl(r["pullsecret"]), "06e": cl(r["hub"]),
        "07a": cl(r["sub"]), "07b": cl(r["csv"]), "08a": cl(r["pgcluster"]), "08b": cl(r["pgpod"]),
        "10a": (GEN / "rewrite" / "catalog.json").is_file(), "10b": (GEN / "rewrite" / "catalog-rewritten.json").is_file(),
        "10d": r["rw_image"], "10e": cl(r["rw_cs"]), "10f": cl(r["rw_sub"] and r["csv"]),
        "11b": cl(r["allowed"]),
    }
    return {"connected": up, "done": done, "needs": NEEDS, "envneeds": r["envneeds"], "t": time.time()}


_cache = {"t": 0, "v": None}
_lock = threading.Lock()


def get(max_age=3):
    """Cached, so several open pages do not each run the probes."""
    with _lock:
        if _cache["v"] is None or time.time() - _cache["t"] > max_age:
            _cache["v"] = compute()
            _cache["t"] = time.time()
        return _cache["v"]
