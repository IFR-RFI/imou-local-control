"""Modo demo: la interfaz web real con tres cámaras simuladas, sin red ni cámaras.

    python3 tools/demo_web.py            # → http://127.0.0.1:8090

Las respuestas salen de `tools/demo/fixture.json`: llamadas DVRIP grabadas de cámaras reales (una fija, una con
foco y una motorizada) con números de serie, MAC, IPs y contraseñas sustituidos. Los cambios que se guarden
quedan solo en memoria. Sirve para probar la web y para las capturas del README.
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from imoulocal import dhip, dvrip, onvif, web  # noqa: E402

FIXTURE = json.loads((HERE / "demo" / "fixture.json").read_text())
IMAGES = {host: HERE / "demo" / f"cam{i + 1}.jpg" for i, host in enumerate(FIXTURE)}
# Órdenes que en la demo se dan por buenas aunque no se grabaran (mover la PTZ, etc.)
ACCEPT = ("ptz.start", "ptz.stop", "ptz.moveAbsolutely", "ptz.moveContinuously", "ptz.stopMove",
          "configManager.setConfig", "global.setCurrentTime")


class _State:
    def __init__(self, host):
        self.calls = FIXTURE[host]
        self.tables = {}
        for c in self.calls:
            if c["method"] == "configManager.getConfig" and c["response"].get("result"):
                self.tables.setdefault(c["params"]["name"], (c["response"].get("params") or {}).get("table"))
        self.lock = threading.Lock()


STATES = {h: _State(h) for h in FIXTURE}


class FakeClient(dvrip.Client):
    """Igual que dvrip.Client, pero responde con lo grabado en lugar de hablar con una cámara."""

    def __init__(self, host, user="admin", password="", *a, **kw):
        self.host, self.user, self.password = host, user, password
        self.session, self._id, self._lock = 1, 0, threading.Lock()
        self.state = STATES.get(host)

    def connect(self):
        if self.state is None:
            raise ConnectionError(f"{self.host}: no es una cámara de la demo")
        return self

    def close(self):
        pass

    def keepalive(self):
        return True

    def call(self, method, params=None, obj=None, timeout=None):
        st = self.state
        with st.lock:
            if method == "configManager.setConfig":
                st.tables[params["name"]] = copy.deepcopy(params["table"])
                return {"result": True, "params": None}
            if method == "global.getCurrentTime":  # la hora grabada estaría desfasada: dar la actual
                tz = st.tables["NTP"]["TimeZone"]
                now = dvrip.camera_local_now(tz, dvrip.dst_active(st.tables["Locales"], tz))
                return {"result": True, "params": {"time": now}}
            if method == "configManager.getConfig":
                name = (params or {}).get("name")
                if name in st.tables and st.tables[name] is not None:
                    return {"result": True, "params": {"table": copy.deepcopy(st.tables[name])}}
            same = [c for c in st.calls if c["method"] == method and c["params"] == params]
            near = same or [c for c in st.calls if c["method"] == method]
            if near:
                return copy.deepcopy(near[-1]["response"])
            if method in ACCEPT:
                return {"result": True, "params": None}
            return {"result": False, "error": {"code": 268632064, "message": "no disponible en la demo"}}


def fake_snapshot(host, user, password, path, *a, **kw):
    shutil.copyfile(IMAGES.get(host, next(iter(IMAGES.values()))), path)
    return path


def main(port: int = 8090):
    dvrip.Client = FakeClient
    onvif.snapshot = fake_snapshot
    dhip.discover = lambda *a, **kw: []
    web._port_open = lambda *a, **kw: True
    web.App.backup = lambda self, name, table: None  # la demo no escribe copias en disco
    print("Modo demo: cámaras simuladas", ", ".join(FIXTURE))
    web.serve(list(FIXTURE), "admin", "demo", port=port)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 8090)
