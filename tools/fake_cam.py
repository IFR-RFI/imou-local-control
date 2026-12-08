#!/usr/bin/env python3
"""Emulates an UNINITIALIZED Imou camera so ConfigTool can initialize it,
and decrypts what ConfigTool sends (DevInit.account / DevInit.access).

Use ONLY a test password. Everything is logged to fake_cam.log.
Usage: python3 fake_cam.py [seconds]
"""
import base64, json, os, select, socket, struct, sys, time
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

DUR = int(sys.argv[1]) if len(sys.argv) > 1 else 1800
HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "..", "local", "fake_cam.log")
KEYF = os.path.join(HERE, "..", "local", "fake_cam_key.pem")
GROUP, PORT = "239.255.255.251", 37810
FAKE_MAC = "02:00:5a:00:00:01"       # locally administered MAC, does not exist on your network
FAKE_SN = "FAKE0TEST000001"


def my_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("192.168.0.1", 9)); ip = s.getsockname()[0]; s.close(); return ip


MY_IP = my_ip()

if os.path.exists(KEYF):
    KEY = serialization.load_pem_private_key(open(KEYF, "rb").read(), None)
else:
    KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    open(KEYF, "wb").write(KEY.private_bytes(serialization.Encoding.PEM,
                                             serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()))
PUB = KEY.public_key().public_numbers()
PUB_STR = "N:%X,E:%06X" % (PUB.n, PUB.e)

devinfo = {
    "AlarmInputChannels": 0, "AlarmOutputChannels": 0, "DeviceClass": "IPC",
    "DeviceType": "IPC-F42-D", "HttpPort": 80, "Port3": 80, "Port": 37777,
    "UnLoginFuncMask": 1,
    "IPv4Address": {"DefaultGateway": "192.168.0.1", "DhcpEnable": True,
                    "IPAddress": MY_IP, "SubnetMask": "255.255.255.0"},
    "MachineName": FAKE_SN, "Manufacturer": "Private", "RemoteVideoInputChannels": 0,
    "SerialNo": FAKE_SN, "DeviceID": "", "Vendor": "LC", "Version": "2.800.0000000.18.R",
    "VideoInputChannels": 1, "VideoOutputChannels": 0, "Init": 1157, "Find": "BC",
    "FindVersion": 1, "CountryCode": "DE",
}
initialized = False


def log(*a):
    line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
    print(line, flush=True)
    with open(LOG, "a") as f:
        f.write(line + "\n")


def dhip(obj):
    body = json.dumps(obj, separators=(",", ":")).encode() + b"\x00"  # the real camera ends with NUL
    return b"\x20\x00\x00\x00DHIP" + b"\x00" * 8 + struct.pack("<II", len(body), 0) * 2 + body


def reply(s, addr, obj):
    pkt = dhip(obj)
    s.sendto(pkt, addr)                  # unicast to the requester
    s.sendto(pkt, (GROUP, PORT))         # and multicast, like the real camera
    log("  >> response", json.dumps(obj)[:300])


def decrypt(p):
    out = {}
    salt = bytes.fromhex(p["salt"])
    try:
        k = KEY.decrypt(salt, padding.PKCS1v15())
        out["rsa"] = "PKCS1v15"
    except Exception:
        n = KEY.private_numbers()
        m = pow(int.from_bytes(salt, "big"), n.d, n.public_numbers.n)
        k = m.to_bytes(256, "big").lstrip(b"\x00")
        out["rsa"] = "raw"
    out["aes_key"] = k.decode("latin-1")
    ct = base64.b64decode(p["content"])
    for mode_name, mode in (("ECB", modes.ECB()), ("CBC0", modes.CBC(b"\x00" * 16))):
        try:
            d = Cipher(algorithms.AES(k[:16] if p.get("cipher") == "AES-128" else k), mode).decryptor()
            pt = d.update(ct) + d.finalize()
            out[mode_name] = pt.decode("latin-1")
        except Exception as e:
            out[mode_name] = f"ERR {e}"
    return out


def main():
    global initialized
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.bind(("", PORT))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                 struct.pack("4s4s", socket.inet_aton(GROUP), socket.inet_aton("0.0.0.0")))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 0)
    log(f"Fake camera at {MY_IP}, MAC {FAKE_MAC}, SN {FAKE_SN}. Waiting for ConfigTool...")
    end = time.time() + DUR
    while time.time() < end:
        r, _, _ = select.select([s], [], [], 1)
        if not r:
            continue
        d, addr = s.recvfrom(65535)
        if addr[0] == MY_IP:
            continue
        i = d.find(b"{")
        if i < 0:
            continue
        try:
            j = json.loads(d[i:].rstrip(b"\x00\n "))
        except ValueError:
            continue
        m, p, mac = j.get("method"), j.get("params") or {}, j.get("mac", "")
        if m == "DHDiscover.search":
            log(f"<< discovery from {addr[0]}:{addr[1]}")
            devinfo["Init"] = 1158 if initialized else 1157
            reply(s, addr, {"mac": FAKE_MAC, "method": "client.notifyDevInfo",
                            "params": {"deviceInfo": devinfo}})
            continue
        if mac.lower() != FAKE_MAC:
            continue
        log(f"<< {addr[0]}:{addr[1]} hdr={d[:i].hex()}")
        log("   ", json.dumps(j)[:2000])
        if m == "Security.getEncryptInfo":
            reply(s, addr, {"mac": FAKE_MAC, "method": "client.notifyEncryptInfo",
                            "params": {"result": True, "asymmetric": "RSA",
                                       "pub": PUB_STR, "cipher": ["AES"]}})
        elif m in ("DevInit.account", "DevInit.access") or "content" in p:
            dec = decrypt(p)
            log("   *** DECRYPTED", m, json.dumps(dec, ensure_ascii=False))
            if m == "DevInit.account":
                initialized = True
            # Real response observed on an IPC-F42-D: client.notifyDevInit {"result": true}
            reply(s, addr, {"mac": FAKE_MAC, "method": "client.notifyDevInit" if m == "DevInit.account" else "client.notifyDevAccess",
                            "params": {"result": True}})
        else:
            log("   (method not handled)")


if __name__ == "__main__":
    main()
