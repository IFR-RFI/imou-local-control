"""DHIP sobre UDP multicast (239.255.255.251:37810): descubrimiento e inicialización.

Funciona sin login y sin depender de la IP ni de la máscara: los mensajes van por
multicast y la cámara se identifica por su MAC.
"""
from __future__ import annotations

import base64
import json
import re
import secrets
import socket
import struct
import time
from dataclasses import dataclass, field

from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

GROUP = "239.255.255.251"
PORT = 37810


def pack(obj: dict) -> bytes:
    """Cabecera DHIP de 32 bytes + JSON terminado en NUL (como la cámara real)."""
    body = json.dumps(obj, separators=(",", ":")).encode() + b"\x00"
    n = struct.pack("<II", len(body), 0)
    return b"\x20\x00\x00\x00DHIP" + b"\x00" * 8 + n + n + body


def unpack(data: bytes) -> dict | None:
    i = data.find(b"{")
    if i < 0:
        return None
    try:
        return json.loads(data[i:].rstrip(b"\x00\n "))
    except ValueError:
        return None


def _local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("239.255.255.251", 9))
        return s.getsockname()[0]
    finally:
        s.close()


def _socket() -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.bind(("", PORT))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                 struct.pack("4s4s", socket.inet_aton(GROUP), socket.inet_aton("0.0.0.0")))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    return s


@dataclass
class Device:
    ip: str
    mac: str
    info: dict = field(repr=False)

    @property
    def serial(self) -> str:
        return self.info.get("SerialNo", "")

    @property
    def model(self) -> str:
        return self.info.get("DeviceType", "")

    @property
    def init_raw(self) -> int:
        return int(self.info.get("Init", 0))

    @property
    def initialized(self) -> bool | None:
        """Bits bajos de Init: 1 = sin inicializar, 2 = inicializada, 0 = no soportado."""
        return {1: False, 2: True}.get(self.init_raw & 3)

    @property
    def netmask(self) -> str:
        return self.info.get("IPv4Address", {}).get("SubnetMask", "")


def discover(timeout: float = 5.0, repeats: int = 2) -> list[Device]:
    """Busca cámaras Dahua/Imou en la red local. Devuelve una entrada por (IP, MAC)."""
    me = _local_ip()
    s = _socket()
    try:
        q = pack({"method": "DHDiscover.search", "params": {"mac": "", "uni": 1}})
        for _ in range(repeats):
            s.sendto(q, (GROUP, PORT))
            time.sleep(0.3)
        s.settimeout(0.5)
        found: dict[tuple, Device] = {}
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, addr = s.recvfrom(65535)
            except socket.timeout:
                continue
            if addr[0] == me:
                continue
            j = unpack(data)
            if not j or j.get("method") != "client.notifyDevInfo":
                continue
            info = (j.get("params") or {}).get("deviceInfo") or {}
            found[(addr[0], j.get("mac", ""))] = Device(addr[0], j.get("mac", "").lower(), info)
        return sorted(found.values(), key=lambda d: (d.serial, d.ip))
    finally:
        s.close()


def find(mac: str, timeout: float = 5.0) -> Device | None:
    mac = mac.lower()
    for d in discover(timeout):
        if d.mac == mac:
            return d
    return None


def request(mac: str, method: str, params, timeout: float = 5.0, rid: int | None = None) -> list[dict]:
    """Envía una petición DHIP dirigida a una MAC y recoge las respuestas de esa MAC."""
    me = _local_ip()
    s = _socket()
    try:
        msg = {"mac": mac.lower(), "method": method, "params": params}
        if rid is not None:
            msg = {"id": rid, **msg}
        pkt = pack(msg)
        s.sendto(pkt, (GROUP, PORT))
        s.sendto(pkt, ("255.255.255.255", PORT))
        s.settimeout(0.5)
        out, end = [], time.time() + timeout
        while time.time() < end:
            try:
                data, addr = s.recvfrom(65535)
            except socket.timeout:
                continue
            if addr[0] == me:
                continue
            j = unpack(data)
            if not j or str(j.get("mac", "")).lower() != mac.lower():
                continue
            if j.get("method") in ("client.notifyDevInfo", method):
                continue
            out.append(j)
        return out
    finally:
        s.close()


def get_public_key(mac: str, tries: int = 4) -> rsa.RSAPublicKey:
    for _ in range(tries):
        for j in request(mac, "Security.getEncryptInfo", {"uni": 1}):
            pub = (j.get("params") or {}).get("pub", "")
            m = re.match(r"N:([0-9A-Fa-f]+),E:([0-9A-Fa-f]+)", pub)
            if m:
                return rsa.RSAPublicNumbers(int(m.group(2), 16), int(m.group(1), 16)).public_key()
        time.sleep(1)  # la cámara ignora ráfagas de peticiones
    raise RuntimeError("la cámara no devolvió su clave pública (Security.getEncryptInfo)")


def encrypt_payload(pub: rsa.RSAPublicKey, inner: dict) -> dict:
    """Formato de ConfigTool: AES-128-ECB con relleno de ceros; clave AES (16 bytes
    aleatorios) cifrada con RSA PKCS#1 v1.5 y enviada en hexadecimal como 'salt'."""
    key = secrets.token_bytes(16)
    text = ("{ " + json.dumps(inner, separators=(", ", " : "))[1:-1] + " }\n").encode()
    text += b"\x00" * (-len(text) % 16)
    enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    content = base64.b64encode(enc.update(text) + enc.finalize()).decode()
    return {"cipher": "AES-128", "content": content,
            "salt": pub.encrypt(key, padding.PKCS1v15()).hex(), "uni": 1}


def validate_password(pwd: str) -> str | None:
    """Reglas de Dahua para la contraseña de admin. Devuelve el error o None."""
    kinds = sum(bool(re.search(r, pwd)) for r in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    if not 8 <= len(pwd) <= 32 or kinds < 2:
        return "debe tener 8-32 caracteres y al menos 2 tipos (minúsc., mayúsc., números, símbolos)"
    if re.search(r"['\";:&]", pwd):
        return "no puede contener ' \" ; : &"
    return None


def initialize(mac: str, password: str, mail: str = "") -> tuple[bool, list[dict]]:
    """Pone la contraseña de admin a una cámara sin inicializar (DevInit.account).

    Devuelve (inicializada, respuestas). Respuesta esperada de la cámara:
    {"method": "client.notifyDevInit", "params": {"result": true}}
    """
    err = validate_password(password)
    if err:
        raise ValueError(err)
    pub = get_public_key(mac)
    params = encrypt_payload(pub, {"Mail": mail, "name": "admin", "pwd": password})
    resp = request(mac, "DevInit.account", params, timeout=6, rid=1)
    time.sleep(1)
    dev = find(mac)
    return bool(dev and dev.initialized), resp
