"""DVRIP client (TCP 37777): Dahua login and JSON-RPC calls.

Login (2 steps):
  1. Header a0 01 ...             -> the camera replies "Realm:Login to XXX\\r\\nRandom:NNN\\r\\n"
  2. Header a0 05 ... + hash      -> header b0 .. with error code and SessionID
     hash = user + "&&" + MD5(user:random:MD5(user:realm:pwd)) + MD5(user:random:gen1(pwd))

Calls: 32-byte header f6 00 00 00 + JSON {"method","params","id","session"[,"object"]}.
"""
from __future__ import annotations

import hashlib
import json
import re
import socket
import struct
import threading
import time

DEFAULT_PORT = 37777

LOGIN_ERRORS = {
    b"\x01\x00": "wrong password",
    b"\x01\x01": "invalid user",
    b"\x01\x04": "account locked (too many attempts; wait ~5 min)",
    b"\x01\x05": "code 0x0105 (undocumented)",
    b"\x01\x11": "device not initialized (use 'imou init')",
    b"\x01\x13": "not implemented",
    b"\x03\x03": "user already connected",
}


class DahuaError(Exception):
    pass


def gen1_hash(password: str) -> str:
    """Dahua 'gen1' hash: MD5 compressed to 8 alphanumeric characters."""
    d = hashlib.md5(password.encode("latin-1")).digest()
    out = []
    for i in range(0, 16, 2):
        c = (d[i] + d[i + 1]) % 62
        out.append(chr(c + 48 if c < 10 else c + 55 if c < 36 else c + 61))
    return "".join(out)


def _md5u(s: str) -> str:
    return hashlib.md5(s.encode("latin-1")).hexdigest().upper()


def login_hash(user: str, password: str, realm: str, random: str) -> str:
    gen2 = _md5u(f"{user}:{realm}:{password}")
    return f"{user}&&" + _md5u(f"{user}:{random}:{gen2}") + _md5u(f"{user}:{random}:{gen1_hash(password)}")


class Client:
    """Authenticated session with the camera. Use it as a context manager."""

    def __init__(self, host: str, user: str, password: str, port: int = DEFAULT_PORT, timeout: float = 15):
        self.host, self.port = host, port
        self.user, self.password = user, password
        self.timeout = timeout
        self.sock: socket.socket | None = None
        self.session = 0
        self._id = 0
        self._lock = threading.RLock()
        self.callbacks: list[dict] = []  # received notifications (events, etc.)

    # -- connection -------------------------------------------------------
    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.close()

    def connect(self):
        self.sock = socket.create_connection((self.host, self.port), self.timeout)
        self.sock.settimeout(self.timeout)
        self._login()

    def close(self):
        if self.sock:
            try:
                self.call("global.logout")
            except Exception:
                pass
            self.sock.close()
            self.sock = None

    # -- transport --------------------------------------------------------
    def _recv_exact(self, n: int) -> bytes:
        b = b""
        while len(b) < n:
            c = self.sock.recv(n - len(b))
            if not c:
                raise DahuaError("the camera closed the connection")
            b += c
        return b

    def _recv_packet(self) -> tuple[bytes, bytes]:
        hdr = self._recv_exact(32)
        n = struct.unpack("<I", hdr[4:8])[0]
        return hdr, (self._recv_exact(n) if n else b"")

    def _login(self):
        self.sock.sendall(bytes.fromhex("a0010000") + b"\x00" * 20 + bytes.fromhex("050201010000a1aa"))
        _, body = self._recv_packet()
        txt = body.decode("latin-1")
        try:
            realm = re.search(r"Realm:(.*?)\r\n", txt).group(1)
            rnd = re.search(r"Random:(.*?)\r\n", txt).group(1)
        except AttributeError:
            raise DahuaError(f"unexpected login response: {txt!r}")
        h = login_hash(self.user, self.password, realm, rnd).encode("latin-1")
        self.sock.sendall(bytes.fromhex("a0050000") + struct.pack("<I", len(h)) + b"\x00" * 16
                          + bytes.fromhex("050200080000a1aa") + h)
        hdr, _ = self._recv_packet()
        code = hdr[8:10]
        if code != b"\x00\x08":
            msg = LOGIN_ERRORS.get(code, f"unknown code {code.hex()}")
            if code == b"\x01\x00":
                msg += f" (attempts left: {struct.unpack('>H', hdr[28:30])[0]})"
            raise DahuaError("login failed: " + msg)
        self.session = struct.unpack("<I", hdr[16:20])[0]

    def call(self, method: str, params=None, obj: int | None = None, timeout: float | None = None) -> dict:
        """JSON-RPC call. Returns the full JSON response."""
        with self._lock:
            self._id += 1
            rid = self._id
            msg = {"method": method, "params": params, "id": rid, "session": self.session}
            if obj is not None:
                msg["object"] = obj
            body = json.dumps(msg).encode()
            n = struct.pack("<I", len(body))
            hdr = (bytes.fromhex("f6000000") + n + struct.pack("<I", rid) + b"\x00" * 4 + n + b"\x00" * 4
                   + struct.pack("<I", self.session) + b"\x00" * 4)
            self.sock.sendall(hdr + body)
            old = self.sock.gettimeout()
            if timeout:
                self.sock.settimeout(timeout)
            try:
                buf = b""
                while True:
                    _, chunk = self._recv_packet()
                    buf += chunk
                    try:
                        j = json.loads(buf.rstrip(b"\x00").decode("latin-1"))
                    except ValueError:
                        continue
                    buf = b""
                    if "callback" in j or (j.get("method") and "id" not in j):
                        self.callbacks.append(j)
                        continue
                    if j.get("id") == rid:
                        return j
            finally:
                self.sock.settimeout(old)

    def result(self, method: str, params=None, obj: int | None = None, timeout: float | None = None):
        """Like call(), but raises DahuaError if result is false and returns params (or result)."""
        j = self.call(method, params, obj, timeout)
        if j.get("result") is False:
            raise DahuaError(f"{method}: {j.get('error')}")
        return j.get("params") if j.get("params") is not None else j.get("result")

    def recv_notification(self, timeout: float) -> dict | None:
        """Waits for an unsolicited notification (e.g. events after eventManager.attach)."""
        if self.callbacks:
            return self.callbacks.pop(0)
        with self._lock:
            old = self.sock.gettimeout()
            self.sock.settimeout(timeout)
            try:
                _, body = self._recv_packet()
                return json.loads(body.rstrip(b"\x00").decode("latin-1"))
            except (socket.timeout, TimeoutError):
                return None
            finally:
                self.sock.settimeout(old)

    def keepalive(self) -> bool:
        return bool(self.call("global.keepAlive", {"timeout": 60, "active": True}).get("result"))

    # -- configuration ---------------------------------------------------
    # The camera sometimes rejects a call with "Authority:check failure" (code 285278249) when several
    # sessions are open (e.g. `imou watch` + the web UI). It is transient, so the call is retried.
    TRANSIENT = {285278249}

    def _result_retry(self, method: str, params, tries: int = 3):
        import time
        for i in range(tries):
            try:
                return self.result(method, params)
            except DahuaError as e:
                if i == tries - 1 or not any(str(code) in str(e) for code in self.TRANSIENT):
                    raise
                time.sleep(1 + i)

    def get_config(self, name: str):
        return self._result_retry("configManager.getConfig", {"name": name})["table"]

    def set_config(self, name: str, table) -> dict:
        return self._result_retry("configManager.setConfig", {"name": name, "table": table, "options": []})

    def get_default(self, name: str):
        return self.result("configManager.getDefault", {"name": name})["table"]

    def list_methods(self, service: str) -> list[str]:
        j = self.call(f"{service}.listMethod")
        return (j.get("params") or {}).get("method", []) if j.get("result") else []

    def instance(self, factory_method: str, params=None) -> int:
        j = self.call(factory_method, params)
        if not isinstance(j.get("result"), int) or isinstance(j.get("result"), bool):
            raise DahuaError(f"{factory_method}: {j.get('error')}")
        return j["result"]


# Dahua NTP.TimeZone index -> offset in minutes from UTC.
# Verified on the camera: 1 (GMT+1) and 13 (GMT+8). The rest follow Dahua's standard table.
TZ_OFFSETS_MIN = {
    0: 0, 1: 60, 2: 120, 3: 180, 4: 210, 5: 240, 6: 270, 7: 300, 8: 330, 9: 345, 10: 360, 11: 390,
    12: 420, 13: 480, 14: 540, 15: 570, 16: 600, 17: 660, 18: 720, 19: 780, 20: -60, 21: -120,
    22: -180, 23: -210, 24: -240, 25: -300, 26: -360, 27: -420, 28: -480, 29: -540, 30: -600,
    31: -660, 32: -720,
}


def camera_local_now(tz_index: int, dst: bool = False) -> str:
    """Camera local time for global.setCurrentTime (which expects local time, not UTC)."""
    from datetime import datetime, timedelta, timezone
    t = datetime.now(timezone.utc) + timedelta(minutes=TZ_OFFSETS_MIN[tz_index] + (60 if dst else 0))
    return t.strftime("%Y-%m-%d %H:%M:%S")


def _dst_rule_date(rule: dict, year: int):
    """Date/time of a Locales.DSTStart/DSTEnd rule. Week: -1 = last, 1..5 = nth, with Day = weekday
    (0 = Sunday); Week 0 = fixed date (Day = day of month). This is how the Imou app configures it."""
    import calendar
    from datetime import datetime
    m, w, d, h, mi = rule["Month"], rule["Week"], rule["Day"], rule.get("Hour", 0), rule.get("Minute", 0)
    if w == 0:
        return datetime(year, m, max(1, d), h, mi)
    days = calendar.monthrange(year, m)[1]
    matches = [x for x in range(1, days + 1) if (datetime(year, m, x).weekday() + 1) % 7 == d]
    return datetime(year, m, matches[-1] if w < 0 else matches[min(w, len(matches)) - 1], h, mi)


def dst_active(locales: dict, tz_index: int, now_utc=None) -> bool:
    """Is the camera in daylight saving time now, according to its rules (Locales) and its zone?"""
    from datetime import datetime, timedelta, timezone
    if not locales.get("DSTEnable"):
        return False
    now_utc = now_utc or datetime.now(timezone.utc)
    std = (now_utc + timedelta(minutes=TZ_OFFSETS_MIN[tz_index])).replace(tzinfo=None)
    start = _dst_rule_date(locales["DSTStart"], std.year)
    end = _dst_rule_date(locales["DSTEnd"], std.year) - timedelta(hours=1)  # the end time is in DST
    return start <= std < end if start < end else not (end <= std < start)


SENSITIVE = re.compile(r"(?i)^(keys?|password|pwd|psk|passphrase|checkcode)$")


def redact(o):
    """Hides sensitive fields (WiFi keys, passwords) before displaying or saving."""
    if isinstance(o, dict):
        return {k: ("<HIDDEN>" if SENSITIVE.match(k) and v not in ("", [], None, ["", "", "", ""]) else redact(v))
                for k, v in o.items()}
    if isinstance(o, list):
        return [redact(x) for x in o]
    return o
