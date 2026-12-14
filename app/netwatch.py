"""Network traffic evidence for the demo: which hostnames does the environment talk to?

Two vantage points, both passive and without root on the host:

  cluster  netcap_vm.py runs inside the OpenShift Local VM (over ssh) and reports every DNS lookup,
           TLS server name and new TCP connection that leaves the node. Pods are included, because OVN
           source-NATs them out through the same interface. This is what answers "does the cluster still
           talk to the EDB registry?".
  host     the tools on this machine that legitimately read from the source registries (oc-mirror, opm
           during steps 03 and 05) are pointed at a tiny logging proxy. It only tunnels (CONNECT) and
           records the hostname; it does not look inside the TLS stream.
"""
import atexit
import base64
import ipaddress
import json
import select
import socket
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRC_KEY = Path.home() / ".crc/machines/crc/id_ed25519"

# (category, suffixes). First match wins. Anything else that is not internal is "other".
CATEGORIES = [
    ("edb", ("enterprisedb.com", "enterprisedb.io", "edb.com", "edbcloud.com", "edb-cloud.com")),
    ("redhat", ("redhat.io", "redhat.com", "quay.io", "openshift.com", "openshift.org", "openshiftapps.com")),
    ("internal", (".svc", ".cluster.local", "cluster.local", ".local", ".testing", "localhost", ".internal")),
]


def classify(host):
    h = host.lower().rstrip(".")
    try:
        ip = ipaddress.ip_address(h)
        return "internal" if ip.is_private or ip.is_loopback or ip.is_link_local else "other"
    except ValueError:
        pass
    for cat, sufs in CATEGORIES:
        if any(h == s.lstrip(".") or h.endswith("." + s.lstrip(".")) for s in sufs):
            return cat
    return "other"


class Watch:
    def __init__(self, current_step):
        self.current_step = current_step            # callable -> label of the running step, or ""
        self.lock = threading.Lock()
        self.rows = {}                              # (source, host) -> aggregate
        self.events = deque(maxlen=5000)            # newest first; the steps list and the filters work on this, not on the last few rows
        self.step_counts = {}                       # step -> events seen since the last clear (never evicted)
        self.since = time.time()
        self.vm = {"state": "waiting", "detail": "waiting for the OpenShift Local VM", "since": None}
        self.proc = None
        self.proxy_port = None
        self._stop = False

    # ------------------------------------------------------------------ recording
    def record(self, source, kind, host, ip="", port=0):
        host = (host or ip or "").lower().rstrip(".")
        if not host:
            return
        cat = classify(host)
        if source == "cluster" and kind == "conn" and cat == "internal" and not host.endswith(("testing", "svc", "local")):
            return                                  # pod-to-pod connections by bare IP are not interesting
        now = time.time()
        step = self.current_step()
        with self.lock:
            r = self.rows.setdefault((source, host), {
                "source": source, "host": host, "cat": cat, "dns": 0, "sni": 0, "conn": 0, "http": 0, "connect": 0,
                "first": now, "last": now, "ports": set(), "ips": set(), "steps": set()})
            r[kind] = r.get(kind, 0) + 1
            r["last"] = now
            if port:
                r["ports"].add(port)
            if ip:
                r["ips"].add(ip)
            if step:
                r["steps"].add(step)
            self.step_counts[step] = self.step_counts.get(step, 0) + 1
            self.events.appendleft({"t": now, "source": source, "kind": kind, "host": host, "port": port, "cat": cat, "step": step})

    def clear(self):
        with self.lock:
            self.rows.clear()
            self.events.clear()
            self.step_counts.clear()
            self.since = time.time()

    def summary(self, step=None, hide_idle=False, limit=300):
        with self.lock:
            rows = [dict(r, ports=sorted(r["ports"]), ips=sorted(r["ips"])[:4], steps=sorted(r["steps"])) for r in self.rows.values()]
            matching = [e for e in self.events if (not hide_idle or e["step"]) and (not step or step == "all" or e["step"] == step)]
            counts = dict(self.step_counts)
        edb_cluster = sum(r["dns"] + r["sni"] + r["conn"] + r["http"] for r in rows if r["source"] == "cluster" and r["cat"] == "edb")
        edb_host = sum(r["dns"] + r["sni"] + r["conn"] + r["http"] + r["connect"] for r in rows if r["source"] == "host" and r["cat"] == "edb")
        order = {"edb": 0, "redhat": 1, "other": 2, "internal": 3}
        rows.sort(key=lambda r: (order[r["cat"]], r["host"]))
        return {"since": self.since, "vm": self.vm, "rows": rows, "recent": matching[:limit], "recent_total": len(matching), "steps": counts,
                "verdict": {"cluster_edb": edb_cluster, "host_edb": edb_host,
                            "cluster_external": sum(1 for r in rows if r["source"] == "cluster" and r["cat"] in ("edb", "redhat", "other"))}}

    # ------------------------------------------------------------------ cluster side: observer inside the VM
    def _ssh(self, remote_cmd, tty=False, timeout=8):
        port, host = self._ssh_target()
        cmd = ["ssh", "-i", str(CRC_KEY), "-p", port, "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
               "-o", "LogLevel=ERROR", "-o", f"ConnectTimeout={timeout}", "-o", "ServerAliveInterval=10"]
        if tty:
            cmd.append("-tt")           # when ssh goes away the remote observer gets SIGHUP and stops
        return cmd + [f"core@{host}", remote_cmd]

    def _ssh_target(self):
        r = subprocess.run(["crc", "ip"], capture_output=True, text=True, timeout=10)
        ip = r.stdout.strip() or "127.0.0.1"
        return ("2222" if ip == "127.0.0.1" else "22"), ip      # macOS/Windows use a forwarded port

    def probe(self):
        """Positive control: make the VM contact a neutral host, so the audience can see the observer is not blind."""
        r = subprocess.run(self._ssh("curl -s -m 8 -o /dev/null https://example.com; echo $?"), capture_output=True, text=True, timeout=30)
        return r.returncode == 0

    def _vm_loop(self):
        code = base64.b64encode((HERE / "netcap_vm.py").read_bytes()).decode()
        remote = f"sudo python3 -c 'import base64;exec(base64.b64decode(\"{code}\"))'"
        while not self._stop:
            if not CRC_KEY.exists():
                self.vm = {"state": "waiting", "detail": "OpenShift Local has not been created yet", "since": None}
                time.sleep(10)
                continue
            try:
                self.proc = subprocess.Popen(self._ssh(remote, tty=True), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, text=True, bufsize=1)
                for line in self.proc.stdout:
                    try:
                        e = json.loads(line.strip())
                    except ValueError:
                        continue
                    if e.get("k") == "start":
                        self.vm = {"state": "observing", "detail": f"inside the VM on {e.get('iface')}", "since": e.get("t")}
                    elif e.get("k") in ("dns", "sni", "conn", "http"):
                        self.record("cluster", e["k"], e.get("host"), e.get("ip", ""), e.get("port", 0))
                self.proc.wait()
            except (OSError, subprocess.SubprocessError):
                pass
            self.vm = {"state": "waiting", "detail": "waiting for the OpenShift Local VM", "since": None}
            time.sleep(8)

    # ------------------------------------------------------------------ host side: logging proxy
    def _relay(self, a, b):
        socks = [a, b]
        try:
            while True:
                r, _, _ = select.select(socks, [], [], 120)
                if not r:
                    return
                for s in r:
                    data = s.recv(65536)
                    if not data:
                        return
                    (b if s is a else a).sendall(data)
        except OSError:
            return
        finally:
            for s in socks:
                try:
                    s.close()
                except OSError:
                    pass

    def _client(self, c):
        try:
            head = b""
            while b"\r\n\r\n" not in head and len(head) < 65536:
                d = c.recv(4096)
                if not d:
                    c.close()
                    return
                head += d
            first = head.split(b"\r\n", 1)[0].decode("latin-1").split()
            method, target = first[0], first[1]
            if method == "CONNECT":
                host, _, port = target.rpartition(":")
                self.record("host", "connect", host, port=int(port or 443))
                up = socket.create_connection((host, int(port or 443)), timeout=15)
                c.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            else:                                   # plain http through the proxy: absolute-URI request
                rest = target.split("://", 1)[-1]
                hp, _, path = rest.partition("/")
                host, _, port = hp.partition(":")
                self.record("host", "http", host, port=int(port or 80))
                up = socket.create_connection((host, int(port or 80)), timeout=15)
                head = head.replace(target.encode(), ("/" + path).encode(), 1)
                up.sendall(head)
                head = b""
            if head and method == "CONNECT" and head.split(b"\r\n\r\n", 1)[1]:
                up.sendall(head.split(b"\r\n\r\n", 1)[1])
            self._relay(c, up)
        except (OSError, IndexError, ValueError):
            try:
                c.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                c.close()
            except OSError:
                pass

    def _proxy_loop(self, srv):
        while not self._stop:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(c,), daemon=True).start()

    def proxy_env(self, mirror_registry=""):
        """Environment that points a host tool at the logging proxy, except for the cluster and the mirror itself."""
        if not self.proxy_port:
            return {}
        url = f"http://127.0.0.1:{self.proxy_port}"
        skip = ["localhost", "127.0.0.1", ".crc.testing", "api.crc.testing", ".svc", "192.168.0.0/16", "10.0.0.0/8"]
        if mirror_registry:
            skip.append(mirror_registry.split(":")[0])
        np = ",".join(skip)
        return {"HTTPS_PROXY": url, "HTTP_PROXY": url, "https_proxy": url, "http_proxy": url, "NO_PROXY": np, "no_proxy": np}

    # ------------------------------------------------------------------ lifecycle
    def start(self):
        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(64)
        self.proxy_port = srv.getsockname()[1]
        threading.Thread(target=self._proxy_loop, args=(srv,), daemon=True).start()
        threading.Thread(target=self._vm_loop, daemon=True).start()
        atexit.register(self.stop)

    def stop(self):
        self._stop = True
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
