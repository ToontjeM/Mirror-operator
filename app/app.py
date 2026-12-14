"""Web UI for the Mirror-operator demo.

Thin layer over the step scripts in the repo root: the UI shows each script and runs it with
AUTO=1 (no Enter prompts), streaming the output. What is displayed is what runs.
Runs on the host (not in a container) because the scripts need crc, oc, oc-mirror and podman/docker.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from flask import Flask, jsonify, render_template, request

import netwatch
import state

ROOT = Path(__file__).resolve().parent.parent
GEN = ROOT / "generated"
PORT = int(os.environ.get("UI_PORT", "8096"))
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

app = Flask(__name__)


def _current_step():
    j = ACTIVE.get("job")
    return (j.section or j.current or "") if j else ""


WATCH = netwatch.Watch(_current_step)

STEPS = [
    ("00", "Setup", "Provision", "00-provision.sh", "Start OpenShift Local, log in, check tools"),
    ("01", "Setup", "Mirror registry", "01-registry.sh", "Private registry inside the cluster, exposed via the router"),
    ("02", "Setup", "Credentials", "02-login.sh", "Red Hat, EDB and mirror registry logins"),
    ("03", "Mirror", "Discover", "03-discover.sh", "Find the package and channel in the catalog"),
    ("04", "Mirror", "ImageSetConfiguration", "04-imageset.sh", "Tell oc-mirror what to copy"),
    ("05", "Mirror", "Mirror", "05-mirror.sh", "oc-mirror v2 to the private registry"),
    ("06", "Cluster", "Apply mirror config", "06-apply.sh", "IDMS, ITMS, CatalogSource, pull secret, disable default catalogs"),
    ("07", "Cluster", "Install operator", "07-install.sh", "Subscription, InstallPlan, CSV Succeeded"),
    ("08", "Cluster", "Deploy Postgres", "08-deploy-cluster.sh", "Create a Cluster from the mirrored operand image"),
    ("09", "Verify", "Prove it", "09-verify.sh", "Show that the images came from the mirror"),
    ("10", "Optional", "Rewrite catalog", "10-rewrite.sh", "Rewrite the catalog and bundles so no image is named after EDB"),
    ("11", "Optional", "Lock it down", "11-lockdown.sh", "Allow only the mirror (no EDB) and show Postgres still runs"),
    ("99", "Reset", "Deprovision", "99-deprovision.sh", "Remove operator and cluster, stop OpenShift Local"),
]
BY_ID = {s[0]: s for s in STEPS}
NOTES = {
    "05": ("MODE (set in Settings)",
           "<b>direct</b>: one <code>oc-mirror</code> command copies from the source registries straight to the mirror registry. "
           "Faster, good for a live demo.<br><b>disk (air gap)</b>: two hops. 05a mirrors to an archive in <code>mirror-data</code>, "
           "05b pushes that archive to the registry. This tells the air-gap story (carry the archive across the gap) but takes longer and needs more disk.<br>"
           "Change it under <a href=\"#\" data-tab=\"env\">Settings</a>. It is saved to <code>env.sh</code>."),
}
NOTES["03"] = ("Next: choose the channel",
               "Read the channels in the output, then set <code>CHANNEL</code> (and <code>CHANNELS</code>, the ones to mirror) "
               "in <a href=\"#\" data-tab=\"env\">Settings</a> before running step 04.")
EDITABLE = ["OCP_MINOR", "PACKAGE", "CHANNEL", "CHANNELS", "OPERAND_IMAGE", "MIRROR_REGISTRY", "MIRROR_USER", "MODE"]
CHOICES = {"MODE": ["direct", "disk"]}
SAFE_VALUE = re.compile(r"^[A-Za-z0-9._:/@ -]*$")   # no quotes, $, backticks or newlines: the value goes into env.sh
SECRET = re.compile(r"(TOKEN|PASSWORD)", re.I)
FILES = ["imageset-config.yaml", "subscription.yaml", "cluster.yaml", "registry/registry.yaml", "mirror.log", "rewrite/catalogsource.yaml", "rewrite/subscription.yaml", "cluster-locked.yaml"]


# ------------------------------------------------------------------ script parser
# The UI is derived from the scripts, so the two cannot drift apart: `step` starts a section,
# `say` lines are its description, `run`/`poll` lines are its commands, `show_file` marks a file it shows.
# Conditions, loops and other plain shell are not shown.

STEP_RE = re.compile(r'^\s*step\s+(\S+)\s+"(.*)"\s*$')
SAY_RE = re.compile(r'^\s*say\s+"(.*)"\s*$')
RUN_RE = re.compile(r"^\s*run\s+'(.*)'\s*$")
POLL_RE = re.compile(r"^\s*poll\s+'(.*)'\s+\d+\s+\d+\s*$")
FILE_RE = re.compile(r'show_file\s+"([^"]*)"')
ASSIGN_RE = re.compile(r'^(\w+)="(\$GEN/[^"]*)"\s*$')
VAR_RE = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}|\$(\w+)")
# Sections that only apply in some configurations: id -> (setting, values it is shown for)
SECTION_WHEN = {"05": ("MODE", ["direct"]), "05a": ("MODE", ["disk"]), "05b": ("MODE", ["disk"]),
                "99e": ("MANAGE_CRC", ["1"])}


def _subst(text, env):
    """Fill in $VAR / ${VAR:-x} with non-secret settings; leave anything unknown as written."""
    def f(m):
        name, dflt, bare = m.group(1), m.group(2), m.group(3)
        key = name or bare
        if key in env:
            return env[key]
        return dflt if dflt is not None else m.group(0)
    return VAR_RE.sub(f, text)


def _describe(lines, env):
    """say lines -> text. Wrapped lines are joined; blank say = paragraph break; indented lines stay as they are."""
    out, prev = [], None
    for raw in lines:
        t = _subst(raw.replace('\\$', '$').replace('\\"', '"'), env)
        if t == "":
            out.append("\n\n")
        elif out and prev is not None and prev != "" and not prev.startswith(" ") and not t.startswith(" "):
            out.append(" " + t)
        elif out and prev != "":
            out.append("\n" + t)
        else:
            out.append(t)
        prev = t
    return "".join(out).strip()


def parse_script(script, env, only_visible=True):
    sections, cur, alias = [], None, {}
    for line in (ROOT / script).read_text().splitlines():
        m = ASSIGN_RE.match(line)
        if m:
            alias[m.group(1)] = m.group(2)
        m = STEP_RE.match(line)
        if m:
            cur = {"id": m.group(1), "title": m.group(2), "say": [], "cmds": [], "files": []}
            sections.append(cur)
            continue
        if cur is None:
            continue
        if (m := SAY_RE.match(line)) and "$(" not in m.group(1):
            cur["say"].append(m.group(1))
        elif m := RUN_RE.match(line):
            cur["cmds"].append({"kind": "run", "text": m.group(1)})
        elif m := POLL_RE.match(line):
            cur["cmds"].append({"kind": "wait", "text": m.group(1)})
        elif m := FILE_RE.search(line):
            ref = m.group(1)
            ref = alias.get(ref.lstrip("$"), ref)
            cur["files"].append(ref.replace("$GEN", "generated") if "$" not in ref.replace("$GEN", "") else "the files oc-mirror generated")
    out = []
    for sec in sections:
        when = SECTION_WHEN.get(sec["id"])
        if only_visible and when and env.get(when[0]) not in when[1]:
            continue
        out.append({"id": sec["id"], "title": sec["title"], "desc": _describe(sec["say"], env),
                    "cmds": sec["cmds"], "files": sec["files"],
                    "runnable": bool(sec["cmds"] or sec["files"])})
    if len(out) == 1:        # a script with one section: that section is the whole script
        out[0]["runnable"] = True
    return out


# ------------------------------------------------------------------ job runner

class Job:
    def __init__(self, steps, dry, section=None):
        self.id = uuid.uuid4().hex[:8]
        self.steps, self.dry, self.section = steps, dry, section
        self.lines, self.status, self.current = [], "running", None
        self.lock = threading.Lock()
        self.proc = None
        self.stop = False

    def add(self, text):
        with self.lock:
            self.lines.append(text)


JOBS = {}
ACTIVE = {"job": None}


def _pump(job, sid):
    env = dict(os.environ, AUTO="1", GUI="1", TERM="dumb", PYTHONUNBUFFERED="1")
    if job.section:
        env["ONLY"] = job.section
    if job.dry:
        env["DRY_RUN"] = "1"
    if sid in ("03", "05"):      # the steps that read from the source registries: log which hosts they contact
        env.update(WATCH.proxy_env())
    job.proc = subprocess.Popen(
        ["bash", str(ROOT / BY_ID[sid][3])], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0, start_new_session=True)
    buf = b""
    while True:
        chunk = job.proc.stdout.read1(4096) if hasattr(job.proc.stdout, "read1") else job.proc.stdout.read(4096)
        if not chunk:
            break
        buf += chunk
        parts = re.split(rb"\r\n|\n|\r", buf)   # oc-mirror redraws progress with \r
        buf = parts.pop()
        for p in parts:
            job.add(ANSI.sub("", p.decode("utf-8", "replace")))
    if buf:
        job.add(ANSI.sub("", buf.decode("utf-8", "replace")))
    return job.proc.wait()


def _run(job):
    try:
        for sid in job.steps:
            job.current = sid
            job.add(f"##STEP {sid} {job.section or '-'}")
            rc = _pump(job, sid)
            if job.stop:
                job.status = "stopped"
                job.add("##STOPPED")
                return
            if rc != 0:
                job.status = "failed"
                job.add(f"##FAILED {sid} {job.section or '-'} exit {rc}")
                return
            job.add(f"##DONE {sid} {job.section or '-'}")
        job.status = "done"
    finally:
        job.current = None
        ACTIVE["job"] = None


# ------------------------------------------------------------------ helpers

def sh(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, shell=True, cwd=ROOT, capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
        return p.returncode, (p.stdout + p.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, "timed out"


def read_env():
    """Effective settings, taken from env.sh by sourcing it. Secrets are masked."""
    src = ROOT / "env.sh"
    if not src.exists():
        return None
    rc, out = sh(f'set -a; source "{src}" >/dev/null 2>&1; env | grep -E "^(OCP_MINOR|MIRROR_[A-Z]*|RH_PULL_SECRET|EDB_SUBSCRIPTION_TOKEN|PACKAGE|CHANNEL|CHANNELS|OPERAND_IMAGE|MODE|MANAGE_CRC)="')
    rows = []
    for line in out.splitlines():
        k, _, v = line.partition("=")
        if SECRET.search(k):
            v = "set" if v else "(empty)"
        rows.append({"key": k, "value": v, "editable": k in EDITABLE, "choices": CHOICES.get(k)})
    if not any(r["key"] == "MODE" for r in rows):   # lib.sh defaults MODE to direct when env.sh does not set it
        rows.append({"key": "MODE", "value": "direct", "editable": True, "choices": CHOICES["MODE"]})
    return sorted(rows, key=lambda r: r["key"])


# ------------------------------------------------------------------ routes

@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/steps")
def api_steps():
    rows = read_env()
    env = {r["key"]: r["value"] for r in (rows or []) if not SECRET.search(r["key"])}
    env.setdefault("MODE", "direct")
    env.setdefault("MANAGE_CRC", "1")
    env.update(GEN="generated")
    out = []
    for sid, grp, title, script, desc in STEPS:
        out.append({"id": sid, "group": grp, "title": title, "script": script, "desc": desc,
                    "sections": parse_script(script, env), "note": NOTES.get(sid)})
    return jsonify(steps=out, env=rows, env_missing=not (ROOT / "env.sh").exists())


@app.post("/api/env")
def api_env():
    """Update the non-secret settings in env.sh in place (keeps comments and other lines)."""
    src = ROOT / "env.sh"
    if not src.exists():
        return jsonify(error="env.sh not found. Copy env.sh.example to env.sh first."), 400
    if ACTIVE["job"]:
        return jsonify(error="a job is running; wait for it to finish"), 409
    changes = request.get_json(force=True) or {}
    for k, v in changes.items():
        if k not in EDITABLE:
            return jsonify(error=f"{k} cannot be edited here"), 400
        if k in CHOICES and v not in CHOICES[k]:
            return jsonify(error=f"{k} must be one of: {', '.join(CHOICES[k])}"), 400
        if not isinstance(v, str) or not SAFE_VALUE.match(v.strip()):
            return jsonify(error=f"{k}: only letters, digits and . _ : / @ - and spaces are allowed"), 400
    text = src.read_text()
    for k, v in changes.items():
        v = v.strip()
        pat = re.compile(rf'^(export {k}=)("[^"\n]*"|[^\s#]*)(.*)$', re.M)
        if pat.search(text):
            text = pat.sub(lambda m: f'{m.group(1)}"{v}"{m.group(3)}', text, count=1)
        else:
            text = text.rstrip("\n") + f'\nexport {k}="{v}"\n'
    src.write_text(text)
    return jsonify(ok=True, env=read_env())


@app.post("/api/run")
def api_run():
    body = request.get_json(force=True)
    a, b = body.get("from"), body.get("to") or body.get("from")
    ids = [s[0] for s in STEPS]
    if a not in ids or b not in ids or ids.index(a) > ids.index(b):
        return jsonify(error="bad step range"), 400
    if ACTIVE["job"]:
        return jsonify(error="a job is already running"), 409
    chosen = ids[ids.index(a):ids.index(b) + 1]
    section = body.get("section")
    if section and not (a == b and any(x["id"] == section for x in parse_script(BY_ID[a][3], {}, only_visible=False))):
        return jsonify(error="unknown section"), 400
    job = Job(chosen, bool(body.get("dry")), section or None)
    JOBS[job.id] = job
    ACTIVE["job"] = job
    threading.Thread(target=_run, args=(job,), daemon=True).start()
    return jsonify(job=job.id)


@app.get("/api/jobs/<job_id>")
def api_job(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify(error="unknown job"), 404
    off = int(request.args.get("offset", 0))
    with job.lock:
        lines = job.lines[off:]
    return jsonify(status=job.status, current=job.current, lines=lines, offset=off + len(lines))


@app.post("/api/jobs/<job_id>/stop")
def api_stop(job_id):
    job = JOBS.get(job_id)
    if not job or not job.proc or job.status != "running":
        return jsonify(ok=False)
    import signal
    job.stop = True
    try:
        os.killpg(job.proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    return jsonify(ok=True)


@app.post("/api/reset")
def api_reset():
    """Same cleanup as step 00a: generated/, oc-mirror's working-dir and the disk-mode archive. The cluster is not touched."""
    if ACTIVE["job"]:
        return jsonify(error="a job is running; stop it first"), 409
    for p in list(GEN.iterdir()):
        shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
    WATCH.clear()
    shutil.rmtree(ROOT / "mirror-data" / "working-dir", ignore_errors=True)
    for f in (ROOT / "mirror-data").glob("mirror_*.tar"):      # the disk-mode archive
        f.unlink()
    return jsonify(ok=True)


@app.get("/api/net")
def api_net():
    return jsonify(WATCH.summary(step=request.args.get("step"), hide_idle=request.args.get("hide_idle") == "1"))


@app.post("/api/net/clear")
def api_net_clear():
    WATCH.clear()
    return jsonify(ok=True)


@app.post("/api/net/probe")
def api_net_probe():
    """Positive control: the VM fetches https://example.com so the observer can be seen working."""
    return jsonify(ok=WATCH.probe())


@app.get("/api/state")
def api_state():
    return jsonify(state.get(max_age=0 if request.args.get("fresh") else 3))


@app.get("/api/active")
def api_active():
    j = ACTIVE["job"]
    return jsonify(job=j.id if j else None)


@app.get("/api/files")
def api_files():
    out = []
    cr = ROOT / "mirror-data/working-dir/cluster-resources"
    paths = [("generated/" + f, GEN / f) for f in FILES]
    if cr.is_dir():
        paths += [(f"cluster-resources/{p.name}", p) for p in sorted(cr.glob("*.yaml"))]
    for name, p in paths:
        if p.is_file():
            txt = p.read_text(errors="replace")
            if name.endswith(".log"):
                txt = "\n".join(txt.splitlines()[-200:])
            out.append({"name": name, "text": txt})
    return jsonify(out)


@app.get("/api/status")
def api_status():
    """Live view of the environment. Each check is a short, read-only command."""
    checks = []

    def add(name, cmd, ok_when=None, timeout=12):
        rc, out = sh(cmd, timeout)
        ok = rc == 0 and (ok_when(out) if ok_when else bool(out))
        checks.append({"name": name, "ok": ok, "detail": out.splitlines()[0][:140] if out else ""})
        return out

    # OpenShift Local: report VM + OpenShift state, and while a job is running, the tail of its output
    # (that is where `crc start` prints its progress).
    rc, raw = sh("crc status -o json", 12)
    st = {}
    try:
        st = json.loads(raw)
    except ValueError:
        pass
    vm, ocp = st.get("crcStatus") or "Unknown", st.get("openshiftStatus") or "Unknown"
    running = ocp == "Running"
    job = ACTIVE["job"]
    progress = []
    if job and not running:
        with job.lock:
            progress = [l for l in job.lines[-40:] if l.strip() and not l.startswith("##")][-14:]
    checks.append({"name": "OpenShift Local", "ok": running, "detail": f"VM {vm} · OpenShift {ocp}"})
    crc = {"vm": vm, "openshift": ocp, "running": running, "starting": bool(job) and not running, "progress": progress}
    if not running:
        return jsonify(checks=checks, crc=crc, objects="OpenShift Local is not running. Run step 00.")
    # crc can report OpenShift as Running before `oc` is logged in (step 00 logs in afterwards).
    # Until then every oc command only prints a kubeconfig error, so show nothing instead of that.
    server = add("Logged in", "oc whoami --show-server 2>/dev/null")
    if not checks[-1]["ok"]:
        checks[-1]["detail"] = "not logged in yet"
        return jsonify(checks=checks, crc=crc, objects="")
    add("Cluster version", "oc get clusterversion version -o jsonpath='{.status.desired.version}'")
    add("Mirror registry", "oc get deploy mirror-registry -n mirror-registry -o jsonpath='{.status.readyReplicas} ready'",
        lambda o: o.startswith("1"))
    add("Mirror mappings", "oc get imagedigestmirrorset,imagetagmirrorset --no-headers | wc -l | tr -d ' '",
        lambda o: o not in ("", "0"))
    add("Default catalogs off", "oc get operatorhub cluster -o jsonpath='{.spec.disableAllDefaultSources}'",
        lambda o: o == "true")
    add("Operator CSV", "oc get csv -n openshift-operators --no-headers -o custom-columns=N:.metadata.name,P:.status.phase | grep -i postgres",
        lambda o: "Succeeded" in o)
    add("Postgres cluster", "oc get pods -n pg-demo --no-headers 2>/dev/null | grep ' Running '")
    _, objs = sh("oc get catalogsource -n openshift-marketplace 2>&1; echo; oc get csv -n openshift-operators 2>&1; echo; "
                 "oc get cluster,pods -n pg-demo 2>&1 | grep -v 'No resources found\\|doesn.t have a resource type'", 20)
    return jsonify(checks=checks, crc=crc, objects=objs)


if __name__ == "__main__":
    import signal
    signal.signal(signal.SIGTERM, lambda *_: (WATCH.stop(), os._exit(0)))     # ui-stop.sh: also stop the observer in the VM
    WATCH.start()
    app.run(host="127.0.0.1", port=PORT, threaded=True)
