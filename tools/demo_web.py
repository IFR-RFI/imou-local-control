"""Demo mode: the real web UI with three simulated cameras, no network or cameras needed.

    python3 tools/demo_web.py            # → http://127.0.0.1:8090

Responses come from `tools/demo/fixture.json`: DVRIP calls recorded from real cameras (one fixed, one with
focus and one motorized) with serial numbers, MACs, IPs and passwords replaced. Saved changes stay in memory
only. Used to test the web UI and for the README screenshots.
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
# Commands accepted in the demo even if they were not recorded (moving the PTZ, etc.)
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
    """Same as dvrip.Client, but replies with the recorded data instead of talking to a camera."""

    def __init__(self, host, user="admin", password="", *a, **kw):
        self.host, self.user, self.password = host, user, password
        self.session, self._id, self._lock = 1, 0, threading.Lock()
        self.state = STATES.get(host)

    def connect(self):
        if self.state is None:
            raise ConnectionError(f"{self.host}: not a demo camera")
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
            if method == "global.getCurrentTime":  # the recorded time would be stale: return the current one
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
            return {"result": False, "error": {"code": 268632064, "message": "not available in the demo"}}


def fake_snapshot(host, user, password, path, *a, **kw):
    shutil.copyfile(IMAGES.get(host, next(iter(IMAGES.values()))), path)
    return path


def main(port: int = 8090):
    dvrip.Client = FakeClient
    onvif.snapshot = fake_snapshot
    dhip.discover = lambda *a, **kw: []
    web._port_open = lambda *a, **kw: True
    web.App.backup = lambda self, name, table: None  # the demo does not write backups to disk
    print("Demo mode: simulated cameras", ", ".join(FIXTURE))
    web.serve(list(FIXTURE), "admin", "demo", port=port)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 8090)
