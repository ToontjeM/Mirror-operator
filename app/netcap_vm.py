#!/usr/bin/env python3
"""Passive network observer that runs INSIDE the OpenShift Local VM (piped over ssh, needs root).

RHCOS has no tcpdump, but it has python3, so this reads packets from an AF_PACKET socket and prints one
JSON line per event. It only listens; it sends nothing and changes nothing.

Everything the node and its pods send to the outside world leaves through the default-route interface
(br-ex), pods included (OVN source-NATs them), so one interface is enough. Events:
  dns   a name the node or a pod asked for       {"k":"dns","host":..}
  sni   the server name in a TLS ClientHello     {"k":"sni","host":..,"ip":..,"port":..}
  http  the Host header of a plain HTTP request  {"k":"http","host":..,"ip":..,"port":..}
  conn  a new TCP connection (SYN), with the name we last saw resolve to that IP
Usage: sudo python3 - [interface] < netcap_vm.py
"""
import json
import socket
import struct
import subprocess
import sys
import time


def default_iface():
    out = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True).stdout.split()
    return out[out.index("dev") + 1] if "dev" in out else "br-ex"


def local_ips():
    out = subprocess.run(["ip", "-br", "addr"], capture_output=True, text=True).stdout
    ips = set()
    for tok in out.replace("/", " ").split():
        try:
            socket.inet_aton(tok)
            ips.add(tok)
        except OSError:
            pass
    return ips


def dns_name(b, i):
    """Read a (possibly compressed) DNS name at offset i. Returns (name, offset after the name)."""
    parts, jumped, end, hops = [], False, i, 0
    while i < len(b) and hops < 20:
        n = b[i]
        if n == 0:
            i += 1
            break
        if n & 0xC0 == 0xC0:
            if not jumped:
                end = i + 2
            i, jumped, hops = ((n & 0x3F) << 8) | b[i + 1], True, hops + 1
            continue
        parts.append(b[i + 1:i + 1 + n].decode("ascii", "replace"))
        i += 1 + n
    return ".".join(parts).lower(), (end if jumped else i)


def parse_dns(p):
    """-> (is_response, [question names], {ip: name}) ; names in answers are followed through CNAMEs."""
    if len(p) < 12:
        return False, [], {}
    flags, qd, an = struct.unpack("!2xHHHxxxx", p[:12])
    i, qs = 12, []
    for _ in range(qd):
        name, i = dns_name(p, i)
        qs.append(name)
        i += 4
    ips = {}
    for _ in range(an):
        name, i = dns_name(p, i)
        if i + 10 > len(p):
            break
        t, _c, _ttl, ln = struct.unpack("!HHIH", p[i:i + 10])
        i += 10
        if t == 1 and ln == 4:
            ips[socket.inet_ntoa(p[i:i + 4])] = qs[0] if qs else name      # report the name that was asked for
        i += ln
    return bool(flags & 0x8000), qs, ips


def sni_of(p):
    """Server name from a TLS ClientHello, or None."""
    try:
        if p[0] != 0x16 or p[5] != 0x01:
            return None
        i = 9 + 2 + 32
        i += 1 + p[i]                                   # session id
        i += 2 + struct.unpack("!H", p[i:i + 2])[0]     # cipher suites
        i += 1 + p[i]                                   # compression
        end = i + 2 + struct.unpack("!H", p[i:i + 2])[0]
        i += 2
        while i + 4 <= end:
            t, ln = struct.unpack("!HH", p[i:i + 4])
            i += 4
            if t == 0:                                  # server_name
                return p[i + 5:i + 5 + struct.unpack("!H", p[i + 3:i + 5])[0]].decode("ascii", "replace").lower()
            i += ln
    except (IndexError, struct.error):
        pass
    return None


def http_host(p):
    if p[:4] in (b"GET ", b"HEAD", b"POST", b"PUT ", b"DELE", b"OPTI", b"PATC"):
        for line in p.split(b"\r\n")[1:30]:
            if line[:5].lower() == b"host:":
                return line[5:].strip().decode("ascii", "replace").lower()
    return None


def emit(**kw):
    kw["t"] = round(time.time(), 3)
    print(json.dumps(kw), flush=True)


def main():
    iface = sys.argv[1] if len(sys.argv) > 1 else default_iface()
    mine = local_ips()
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.ntohs(0x0003))
    s.bind((iface, 0))
    names = {}                      # ip -> last name resolved to it
    emit(k="start", iface=iface)
    while True:
        b, _ = s.recvfrom(65535)
        try:
            handle(b, mine, names)
        except (IndexError, struct.error, ValueError):
            pass            # a malformed or truncated packet must never stop the observer


def handle(b, mine, names):
    if len(b) < 34 or b[12:14] != b"\x08\x00":      # IPv4 only
        return
    ihl = (b[14] & 0x0F) * 4
    proto = b[23]
    src, dst = socket.inet_ntoa(b[26:30]), socket.inet_ntoa(b[30:34])
    t = 14 + ihl
    if proto == 17 and len(b) >= t + 8:
        sp, dp = struct.unpack("!HH", b[t:t + 4])
        if 53 in (sp, dp):
            resp, qs, ips = parse_dns(b[t + 8:])
            if not resp:
                for q in qs:
                    emit(k="dns", host=q)
            names.update(ips)
    elif proto == 6 and len(b) >= t + 20:
        sp, dp, _seq, _ack, off, fl = struct.unpack("!HHIIBB", b[t:t + 14])
        data = b[t + (off >> 4) * 4:]
        if src in mine and dst not in mine:                      # leaving the node
            if fl & 0x12 == 0x02:                                # SYN, not SYN/ACK
                emit(k="conn", ip=dst, port=dp, host=names.get(dst, ""))
            elif data:
                h = sni_of(data)
                if h:
                    emit(k="sni", host=h, ip=dst, port=dp)
                elif dp != 443:
                    h = http_host(data)
                    if h:
                        emit(k="http", host=h, ip=dst, port=dp)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
