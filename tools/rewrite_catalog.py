#!/usr/bin/env python3
"""Rewrite an operator catalog so it names the mirror registry instead of the source registries.

oc-mirror leaves the original image names inside the catalog and inside each bundle (the CSV), and relies on
ImageDigestMirrorSet/ImageTagMirrorSet to redirect the pull on the node. The node checks the image name (for example against
allowedRegistries) BEFORE the redirect, so the original registry still has to be allowed. This tool removes the original names:

  bundles   for every bundle in the rendered catalog: take the bundle image from the mirror, replace the source registries in its
            manifests (CSV, RELATED_IMAGE_* variables, annotations) with the mirror, push the result as a new bundle image,
            and write a catalog JSON whose bundle and relatedImages entries point at the new images.
  name      print one image name as it is called in the mirror (used for the Postgres operand image).
  catalog   add that catalog JSON as one layer on top of the mirrored catalog image and push it under a new tag.

Digests are preserved by the mirror (oc-mirror copies by digest), so '<mirror>/k8s/x@sha256:abc' is the same image as
'<source>/k8s/x@sha256:abc'. Only oc is needed; no container daemon. The demo registry speaks plain HTTP, hence --insecure.
"""
import argparse
import gzip
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
from pathlib import Path


def sh(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        sys.exit(f"command failed: {' '.join(cmd)}\n{p.stderr.strip() or p.stdout.strip()}")
    return p.stdout + p.stderr


def read_map(resources):
    """source prefix -> mirror prefix, from the IDMS/ITMS files oc-mirror generated."""
    pairs, mirrors = {}, []
    for f in sorted(Path(resources).glob("idms-*.yaml")) + sorted(Path(resources).glob("itms-*.yaml")):
        mirrors = []
        for line in f.read_text().splitlines():
            s = line.strip()
            if s.startswith("mirrors:") or s.startswith("- mirrors:"):
                mirrors = []
            elif s.startswith("- ") and not s.startswith("- source:"):
                mirrors.append(s[2:].strip())
            elif s.startswith("source:") or s.startswith("- source:"):
                if mirrors:
                    pairs[s.split("source:", 1)[1].strip()] = mirrors[0]
    if not pairs:
        sys.exit(f"no IDMS/ITMS found in {resources}: run steps 05 and 06a first")
    return pairs


class Rewriter:
    def __init__(self, pairs):
        # longest source first, and only whole registry/path prefixes (never part of another host name or URL)
        self.rules = [(re.compile(r"(?<![\w.-])" + re.escape(s) + r"(?=[/@:\s\"']|$)"), m)
                      for s, m in sorted(pairs.items(), key=lambda kv: -len(kv[0]))]
        self.count = 0

    def text(self, t):
        for rx, m in self.rules:
            t, n = rx.subn(m, t)
            self.count += n
        return t

    def tree(self, v):
        if isinstance(v, str):
            return self.text(v)
        if isinstance(v, list):
            return [self.tree(x) for x in v]
        if isinstance(v, dict):
            return {k: self.tree(x) for k, x in v.items()}
        return v


def layer(files):
    """(gzip'd tar, diff id) of a layer holding {path: bytes}, owned by root and world-readable (the registry runs as a random user)."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as t:
        seen = set()
        for path, data in files.items():
            parts = Path(path).parts
            for i in range(1, len(parts)):
                d = "/".join(parts[:i])
                if d not in seen:
                    seen.add(d)
                    ti = tarfile.TarInfo(d)
                    ti.type, ti.mode, ti.mtime = tarfile.DIRTYPE, 0o755, 0
                    t.addfile(ti)
            ti = tarfile.TarInfo(path)
            ti.size, ti.mode, ti.mtime = len(data), 0o644, 0
            t.addfile(ti, io.BytesIO(data))
    tar = raw.getvalue()
    return gzip.compress(tar, mtime=0), "sha256:" + hashlib.sha256(tar).hexdigest()


def split_ref(ref):
    """'host:port/repo/name@sha256:x' or ':tag' -> (host, repo, reference)"""
    host, rest = ref.split("/", 1)
    if "@" in rest:
        repo, reference = rest.split("@", 1)
    elif ":" in rest.rsplit("/", 1)[-1]:
        repo, reference = rest.rsplit(":", 1)
    else:
        repo, reference = rest, "latest"
    return host, repo, reference


class Registry:
    """Just enough of the registry HTTP API to put one more layer on an image and keep its manifest format.
    (oc image append writes a Docker manifest with OCI layers when the base is OCI, which opm and CRI-O reject.)"""
    ACCEPT = ", ".join(["application/vnd.oci.image.index.v1+json", "application/vnd.oci.image.manifest.v1+json",
                        "application/vnd.docker.distribution.manifest.list.v2+json",
                        "application/vnd.docker.distribution.manifest.v2+json"])

    def __init__(self, host, authfile):
        self.base = f"http://{host}"                              # the demo registry speaks plain HTTP
        auths = json.loads(Path(authfile).read_text()).get("auths", {})
        self.auth = ("Basic " + auths[host]["auth"]) if host in auths else None

    def req(self, method, url, data=None, headers=None, ok=(200, 201, 202)):
        h = dict(headers or {})
        if self.auth:
            h["Authorization"] = self.auth
        r = urllib.request.Request(url if url.startswith("http") else self.base + url, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            sys.exit(f"{method} {url}: HTTP {e.code} {e.read()[:200]!r}")

    def manifest(self, repo, ref, arch=None):
        _, body, h = self.req("GET", f"/v2/{repo}/manifests/{ref}", headers={"Accept": self.ACCEPT})
        m = json.loads(body)
        if "manifests" in m:                                      # an index: take the cluster's architecture
            pick = [x for x in m["manifests"] if x.get("platform", {}).get("architecture") == arch and x["platform"].get("os") == "linux"]
            if not pick:
                sys.exit(f"{repo}:{ref} has no linux/{arch} image")
            return self.manifest(repo, pick[0]["digest"])
        return m

    def blob(self, repo, digest):
        return self.req("GET", f"/v2/{repo}/blobs/{digest}")[1]

    def put_blob(self, repo, data):
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        _, _, h = self.req("POST", f"/v2/{repo}/blobs/uploads/")
        loc = h["Location"]
        loc += ("&" if "?" in loc else "?") + "digest=" + digest
        self.req("PUT", loc, data=data, headers={"Content-Type": "application/octet-stream", "Content-Length": str(len(data))})
        return digest, len(data)


def append(args, src, dst, files, workdir, name, arch=None):
    """src + one new layer -> dst (same repository). Returns the digest of the new image manifest."""
    host, repo, ref = split_ref(src)
    dhost, drepo, dref = split_ref(dst)
    if (host, repo) != (dhost, drepo):
        sys.exit("source and destination must be in the same repository")
    reg = Registry(host, args.authfile)
    m = reg.manifest(repo, ref, arch)
    cfg = json.loads(reg.blob(repo, m["config"]["digest"]))
    tar_gz, diff_id = layer(files)
    ldigest, lsize = reg.put_blob(repo, tar_gz)
    oci = m.get("mediaType", "").startswith("application/vnd.oci") or m["layers"][-1]["mediaType"].startswith("application/vnd.oci")
    m["layers"].append({"mediaType": "application/vnd.oci.image.layer.v1.tar+gzip" if oci else "application/vnd.docker.image.rootfs.diff.tar.gzip",
                        "digest": ldigest, "size": lsize})
    cfg.setdefault("rootfs", {}).setdefault("diff_ids", []).append(diff_id)
    cfg.setdefault("history", []).append({"created": "1970-01-01T00:00:00Z", "created_by": "rewrite_catalog.py: " + name})
    cdigest, csize = reg.put_blob(repo, json.dumps(cfg, separators=(",", ":")).encode())
    m["config"] = dict(m["config"], digest=cdigest, size=csize)
    body = json.dumps(m, separators=(",", ":")).encode()
    mt = m.get("mediaType") or ("application/vnd.oci.image.manifest.v1+json" if oci else "application/vnd.docker.distribution.manifest.v2+json")
    reg.req("PUT", f"/v2/{drepo}/manifests/{dref}", data=body, headers={"Content-Type": mt})
    return "sha256:" + hashlib.sha256(body).hexdigest()


def bundles(args):
    pairs = read_map(args.resources)
    rw = Rewriter(pairs)
    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    docs, text, dec, i = [], Path(args.catalog).read_text(), json.JSONDecoder(), 0
    while True:                                                   # opm render writes a stream of JSON objects
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            break
        obj, i = dec.raw_decode(text, i)
        docs.append(obj)
    out = []
    for d in docs:
        if d.get("schema") != "olm.bundle":
            out.append(d)
            continue
        old = d["image"]
        mirrored = rw.text(old)                                   # where the mirror holds the original bundle
        repo = mirrored.split("@")[0]
        ex = work / ("x-" + d["name"])
        shutil.rmtree(ex, ignore_errors=True)                     # oc image extract wants an empty directory
        ex.mkdir(parents=True)
        sh(["oc", "image", "extract", f"--registry-config={args.authfile}", "--insecure", mirrored, f"--path=/:{ex}"])
        changed = {}
        for f in sorted(ex.rglob("*")):
            if f.is_file() and f.suffix in (".yaml", ".yml", ".json"):
                before = f.read_text()
                before_n = rw.count
                after = rw.text(before)
                if after != before:
                    changed[str(f.relative_to(ex))] = after.encode()
                else:
                    rw.count = before_n
        if not changed:
            print(f"  {d['name']}: nothing to rewrite in the bundle, keeping {mirrored}")
            d["image"] = mirrored
        else:
            tag = "rewritten-" + re.sub(r"[^A-Za-z0-9_.-]", "-", d["name"])
            digest = append(args, mirrored, f"{repo}:{tag}", changed, work, d["name"])
            d["image"] = f"{repo}@{digest}"
            print(f"  {d['name']}: {len(changed)} file(s) rewritten -> {d['image']}")
        ri = []
        for r in d.get("relatedImages", []):
            r = dict(r)
            r["image"] = d["image"] if r["image"] == old else rw.text(r["image"])
            ri.append(r)
        d["relatedImages"] = ri
        out.append(rw.tree({k: v for k, v in d.items() if k not in ("image", "relatedImages")}) | {"image": d["image"], "relatedImages": ri})
    Path(args.out).write_text("\n".join(json.dumps(x, indent=2) for x in out) + "\n")
    print(f"wrote {args.out}")


def catalog(args):
    data = Path(args.catalog).read_bytes()
    digest = append(args, args.src, args.dst, {args.path: data}, args.workdir, "catalog", arch=args.arch)
    print(f"pushed {args.dst} ({digest})")


def name(args):
    print(Rewriter(read_map(args.resources)).text(args.image))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bundles")
    b.add_argument("--catalog", required=True, help="opm render output of the mirrored catalog")
    b.add_argument("--out", required=True)
    b.add_argument("--resources", required=True, help="oc-mirror cluster-resources directory (IDMS/ITMS)")
    b.add_argument("--authfile", required=True)
    b.add_argument("--workdir", required=True)
    b.set_defaults(fn=bundles)
    c = sub.add_parser("catalog")
    c.add_argument("--catalog", required=True, help="the rewritten catalog JSON")
    c.add_argument("--src", required=True, help="the mirrored catalog image")
    c.add_argument("--dst", required=True, help="the new catalog image")
    c.add_argument("--path", default="configs/cloud-native-postgresql/catalog.json", help="where the catalog lives in the image")
    c.add_argument("--arch", required=True, help="cluster architecture, e.g. arm64 or amd64")
    c.add_argument("--authfile", required=True)
    c.add_argument("--workdir", required=True)
    c.set_defaults(fn=catalog)
    n = sub.add_parser("name", help="print one image name with its source registry replaced by the mirror")
    n.add_argument("image")
    n.add_argument("--resources", required=True)
    n.set_defaults(fn=name)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
