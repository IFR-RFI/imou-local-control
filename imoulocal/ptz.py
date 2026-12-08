"""Control PTZ (girar, inclinar, zoom, posiciones guardadas) con dos vías:

* **Dahua** (DVRIP, `ptz.*`): la que usa la app; tiene presets. Métodos tomados de la librería ipcmanview
  (`ptz.factory.instance`, `ptz.start`/`ptz.stop` con `code`+`arg1..4`, `ptz.getPresets`, `ptz.getStatus`)
  y códigos de la API HTTP de Dahua (`ptz.cgi`). **Sin probar**: ninguna de las cámaras usadas en la
  investigación es motorizada y ninguna expone `ptz` por DVRIP.
* **ONVIF** (`/onvif/ptz_service`): estándar. Formato validado contra cámaras fijas (exponen un nodo PTZ
  sin motor); en foros hay Imou PTZ que se mueven con `ContinuousMove`, aunque sus presets ONVIF no funcionan.

`PTZ(host, user, password).open()` elige Dahua si la cámara anuncia `ptz.listMethod`; si no, ONVIF.
"""
from __future__ import annotations

import time

from . import dvrip, onvif

# Dirección → (código Dahua, signo pan, signo tilt, signo zoom)
DIRECTIONS = {
    "up": ("Up", 0, 1, 0), "down": ("Down", 0, -1, 0),
    "left": ("Left", -1, 0, 0), "right": ("Right", 1, 0, 0),
    "upleft": ("LeftUp", -1, 1, 0), "upright": ("RightUp", 1, 1, 0),
    "downleft": ("LeftDown", -1, -1, 0), "downright": ("RightDown", 1, -1, 0),
    "zoomin": ("ZoomTele", 0, 0, 1), "zoomout": ("ZoomWide", 0, 0, -1),
}


class PTZError(RuntimeError):
    pass


class PTZ:
    def __init__(self, host: str, user: str, password: str, via: str = "auto"):
        self.host, self.user, self.password, self.via = host, user, password, via
        self.backend = None
        self._client: dvrip.Client | None = None
        self._obj = None
        self._token = None

    # -- conexión
    def open(self):
        if self.via in ("auto", "dahua"):
            c = dvrip.Client(self.host, self.user, self.password)
            c.connect()
            methods = c.list_methods("ptz") or []
            if methods:
                r = c.call("ptz.factory.instance", {"channel": 0})
                obj = r.get("result")
                if obj is None or obj is False:
                    r = c.call("ptz.factory.instance")
                    obj = r.get("result")
                if obj not in (None, False):
                    self._client, self._obj, self.backend = c, (None if obj is True else obj), "dahua"
                    self.methods = methods
                    return self
            c.close()
            if self.via == "dahua":
                raise PTZError("la cámara no expone el servicio 'ptz' por DVRIP")
        self._token = onvif.profile_token(self.host, self.user, self.password)
        self.backend = "onvif"
        return self

    def close(self):
        if self._client:
            self._client.close()

    def __enter__(self):
        return self.open()

    def __exit__(self, *exc):
        self.close()

    def _dahua(self, method, params=None):
        r = self._client.call(method, params, self._obj)
        if not r.get("result"):
            raise PTZError(f"{method}: {r.get('error')}")
        return r.get("params") or {}

    # -- órdenes
    def move(self, direction: str, speed: float = 0.5, seconds: float = 0.5):
        """Mueve en una dirección durante `seconds` y para. speed 0..1."""
        if direction not in DIRECTIONS:
            raise PTZError(f"dirección desconocida: {direction} (válidas: {', '.join(DIRECTIONS)})")
        code, px, ty, zm = DIRECTIONS[direction]
        speed = max(0.05, min(1.0, speed))
        if self.backend == "dahua":
            step = max(1, min(8, round(speed * 8)))  # Dahua: velocidad 1-8 en arg2
            p = {"code": code, "arg1": 0, "arg2": step, "arg3": 0, "arg4": 0}
            self._dahua("ptz.start", p)
            time.sleep(seconds)
            self._dahua("ptz.stop", p)
        else:
            onvif.ptz_move(self.host, self.user, self.password, px * speed, ty * speed, zm * speed,
                           seconds=seconds, token=self._token)

    def stop(self):
        if self.backend == "dahua":
            for code in ("Up", "ZoomTele"):
                self._dahua("ptz.stop", {"code": code, "arg1": 0, "arg2": 0, "arg3": 0, "arg4": 0})
        else:
            onvif.ptz_stop(self.host, self.user, self.password, self._token)

    def has(self, method: str) -> bool:
        return self.backend == "dahua" and f"ptz.{method}" in self.methods

    def presets(self) -> list[dict]:
        if self.backend == "dahua":
            if self.has("getPresets"):
                return [{"id": p.get("Index"), "nombre": p.get("Name", "")}
                        for p in self._dahua("ptz.getPresets").get("presets", [])]
            # IPC-A22E: sin getPresets; las posiciones están en la configuración PtzPreset
            r = self._client.call("configManager.getConfig", {"name": "PtzPreset"})
            table = (r.get("params") or {}).get("table") if r.get("result") else None
            return [{"id": i + 1, "nombre": p.get("Name", ""), "posición": p.get("Position")}
                    for i, p in enumerate(table or []) if p.get("Enable")]
        return [{"id": p["token"], "nombre": p["nombre"]}
                for p in onvif.ptz_presets(self.host, self.user, self.password, self._token)]

    def goto(self, preset):
        if self.backend == "dahua":
            self._dahua("ptz.start", {"code": "GotoPreset", "arg1": 0, "arg2": int(preset), "arg3": 0, "arg4": 0})
        else:
            onvif.ptz_goto_preset(self.host, self.user, self.password, preset, self._token)

    def save(self, preset, name: str = ""):
        """Guarda la posición actual como preset (Dahua: número; ONVIF: nombre)."""
        if self.backend == "dahua":
            self._dahua("ptz.start", {"code": "SetPreset", "arg1": 0, "arg2": int(preset), "arg3": 0, "arg4": 0})
            return preset
        return onvif.ptz_set_preset(self.host, self.user, self.password, name or str(preset), self._token)

    def status(self) -> dict:
        if self.backend == "dahua":
            if not self.has("getStatus"):
                raise PTZError("esta cámara no informa de su posición (no tiene ptz.getStatus)")
            st = self._dahua("ptz.getStatus").get("status", {})
            try:  # "1771,0,0" → décimas de grado
                pan, tilt, zoom = (int(x) for x in str(st.get("Position", "")).split(","))
                st["grados"] = {"giro": pan / 10, "inclinación": tilt / 10, "zoom": zoom}
            except ValueError:
                pass
            return st

    def goto_position(self, pan_deg: float, tilt_deg: float = 0.0):
        """Ir a una posición exacta (grados). Dahua ptz.moveAbsolutely usa coordenadas normalizadas: medido en
        una IPC-A43, giro x = 1 - décimas/1800 (de -1 a 1). La inclinación se supone igual (sin verificar)."""
        if not self.has("moveAbsolutely"):
            raise PTZError("esta cámara no admite posiciones absolutas")
        x = 1 - (pan_deg * 10) / 1800
        x = ((x + 1) % 2) - 1  # al rango -1..1
        y = max(-1.0, min(1.0, tilt_deg * 10 / 1800))
        self._dahua("ptz.moveAbsolutely", {"position": [x, y, 0], "speed": [1, 1, 1]})
        return onvif.ptz_status(self.host, self.user, self.password, self._token)

    def info(self) -> dict:
        d = {"vía": self.backend}
        if self.backend == "dahua":
            d["métodos"] = [m.split(".", 1)[1] for m in self.methods]
        else:
            d.update(onvif.ptz_info(self.host, self.user, self.password))
        return d
