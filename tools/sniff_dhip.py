#!/usr/bin/env python3
"""Captura paquetes DHIP (multicast 239.255.255.251:37810 y broadcast 37810/5050).
Guarda todo en capture_dhip.jsonl. Uso: python3 sniff_dhip.py [segundos]"""
import json, os, select, socket, struct, sys, time

DUR = int(sys.argv[1]) if len(sys.argv) > 1 else 600
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "local", "capture_dhip.jsonl")
socks = []
for port in (37810, 5050):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("", port))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                 struct.pack("4s4s", socket.inet_aton("239.255.255.251"), socket.inet_aton("0.0.0.0")))
    socks.append(s)

print(f"Escuchando {DUR}s... (Ctrl+C para parar)", flush=True)
end = time.time() + DUR
with open(OUT, "a") as f:
    while time.time() < end:
        r, _, _ = select.select(socks, [], [], 1)
        for s in r:
            d, a = s.recvfrom(65535)
            i = d.find(b"{")
            body = d[i:].rstrip(b"\x00").decode("latin-1") if i >= 0 else ""
            rec = {"t": time.strftime("%H:%M:%S"), "src": a[0], "dport": s.getsockname()[1],
                   "len": len(d), "hdr": d[:max(i, 0)].hex(), "body": body}
            if '"notifyDevInfo"' in body or '"DHDiscover.search"' in body:
                rec["body"] = body[:120]  # discovery: abreviado
            f.write(json.dumps(rec) + "\n"); f.flush()
            print(rec["t"], a[0], s.getsockname()[1], body[:150], flush=True)
