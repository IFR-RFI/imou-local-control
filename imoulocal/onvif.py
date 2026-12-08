"""HTTP en el puerto 80: el firmware Imou no tiene web ni CGI, pero SÍ responde a:

  /onvifsnapshot/media_service/snapshot?channel=1&subtype=0   -> JPEG (digest), 640x480 (fijo)
  /onvif/device_service, /onvif/media_service, ...             -> ONVIF (SOAP + WS-Security)

Cualquier otra ruta (incluida "/") deja la conexión colgada sin responder.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import urllib.request
from datetime import datetime, timezone

NS = {
    "device": "http://www.onvif.org/ver10/device/wsdl",
    "media": "http://www.onvif.org/ver10/media/wsdl",
    "imaging": "http://www.onvif.org/ver20/imaging/wsdl",
    "events": "http://www.onvif.org/ver10/events/wsdl",
}


def http_get_digest(host: str, path: str, user: str, password: str, timeout: float = 15,
                    port: int = 80) -> tuple[int, dict, bytes]:
    """GET con autenticación digest (qop=auth) hecha a mano: el manejador de urllib provoca
    '400 Bad Request' en firmwares Imou antiguos (16.R/17.R); así funciona en todos."""
    import http.client
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", path)
        r = conn.getresponse()
        body = r.read()
        if r.status != 401:
            return r.status, dict(r.getheaders()), body
        ch = dict(re.findall(r'(\w+)="?([^",]*)"?', r.getheader("WWW-Authenticate", "")))
        realm, nonce, qop = ch.get("realm", ""), ch.get("nonce", ""), ch.get("qop", "")
        cnonce, nc = os.urandom(8).hex(), "00000001"
        ha1 = hashlib.md5(f"{user}:{realm}:{password}".encode()).hexdigest()
        ha2 = hashlib.md5(f"GET:{path}".encode()).hexdigest()
        if "auth" in qop:
            resp = hashlib.md5(f"{ha1}:{nonce}:{nc}:{cnonce}:auth:{ha2}".encode()).hexdigest()
            auth = (f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{path}", '
                    f'cnonce="{cnonce}", nc={nc}, qop=auth, response="{resp}"')
        else:
            resp = hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode()).hexdigest()
            auth = f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{path}", response="{resp}"'
        conn.request("GET", path, headers={"Authorization": auth})
        r = conn.getresponse()
        return r.status, dict(r.getheaders()), r.read()
    finally:
        conn.close()


def snapshot(host: str, user: str, password: str, out_path: str, timeout: float = 15) -> str:
    status, _, data = http_get_digest(host, "/onvifsnapshot/media_service/snapshot?channel=1&subtype=0",
                                      user, password, timeout)
    if status != 200 or not data.startswith(b"\xff\xd8"):
        raise RuntimeError(f"la cámara no devolvió un JPEG (HTTP {status}: {data[:80]!r})")
    with open(out_path, "wb") as f:
        f.write(data)
    return out_path


def _security_header(user: str, password: str) -> str:
    nonce = os.urandom(16)
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + password.encode()).digest()).decode()
    return (
        '<Security s:mustUnderstand="1" xmlns="http://docs.oasis-open.org/wss/2004/01/'
        'oasis-200401-wss-wssecurity-secext-1.0.xsd"><UsernameToken>'
        f"<Username>{user}</Username>"
        '<Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0'
        f'#PasswordDigest">{digest}</Password>'
        '<Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0'
        f'#Base64Binary">{base64.b64encode(nonce).decode()}</Nonce>'
        '<Created xmlns="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">'
        f"{created}</Created></UsernameToken></Security>"
    )


def soap(host: str, service: str, body_xml: str, user: str | None = None, password: str | None = None,
         timeout: float = 15) -> str:
    """Llamada ONVIF. service: 'device_service', 'media_service', 'imaging_service', 'event_service'."""
    header = _security_header(user, password) if user else ""
    env = ('<?xml version="1.0" encoding="UTF-8"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
           f"<s:Header>{header}</s:Header><s:Body>{body_xml}</s:Body></s:Envelope>")
    req = urllib.request.Request(f"http://{host}/onvif/{service}", data=env.encode(),
                                 headers={"Content-Type": "application/soap+xml; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.read().decode("utf-8", "replace")


def op(host, service, ns_key, operation, user=None, password=None, inner="") -> str:
    return soap(host, service, f'<{operation} xmlns="{NS[ns_key]}">{inner}</{operation}>', user, password)


def strip_xml(xml: str) -> dict:
    """Extrae pares etiqueta→texto (sin prefijos) de una respuesta SOAP; suficiente para inspección."""
    out: dict[str, list[str]] = {}
    for tag, text in re.findall(r"<(?:\w+:)?(\w+)[^>]*>([^<]+)</", xml):
        out.setdefault(tag, []).append(text)
    return {k: (v[0] if len(v) == 1 else v) for k, v in out.items()}


# ------------------------------------------------------------------ PTZ ----
# ONVIF PTZ (estándar). Las cámaras fijas Imou también exponen un nodo "PTZ000" sin motor ni presets, lo que
# permitió validar el formato de las peticiones; el movimiento real está pendiente de probar en una cámara PTZ.

PTZ_NS = "http://www.onvif.org/ver20/ptz/wsdl"
TT_NS = "http://www.onvif.org/ver10/schema"


class OnvifFault(RuntimeError):
    pass


def _ptz(host, user, password, op, inner=""):
    xml = soap(host, "ptz_service", f'<{op} xmlns="{PTZ_NS}">{inner}</{op}>', user, password)
    if "Fault>" in xml:
        reason = re.search(r"<(?:\w+:)?Text[^>]*>([^<]+)<", xml)
        raise OnvifFault(f"{op}: {reason.group(1) if reason else 'fallo SOAP'}")
    return xml


def profile_token(host, user, password) -> str:
    xml = op(host, "media_service", "media", "GetProfiles", user, password)
    m = re.search(r'<(?:\w+:)?Profiles[^>]*token="([^"]+)"', xml)
    if not m:
        raise OnvifFault("la cámara no tiene perfiles de medios")
    return m.group(1)


def _clamp(v: float) -> float:
    return max(-1.0, min(1.0, float(v)))


def ptz_move(host, user, password, pan=0.0, tilt=0.0, zoom=0.0, seconds: float | None = None, token=None):
    """Movimiento continuo. pan/tilt/zoom en -1..1 (velocidad; + = derecha/arriba/acercar).
    Con `seconds`, la cámara se para sola (Timeout ONVIF) y además se envía Stop al acabar."""
    import time
    token = token or profile_token(host, user, password)
    to = f"<Timeout>PT{seconds:g}S</Timeout>" if seconds else ""
    vel = (f'<Velocity><PanTilt xmlns="{TT_NS}" x="{_clamp(pan):.3f}" y="{_clamp(tilt):.3f}"/>'
           f'<Zoom xmlns="{TT_NS}" x="{_clamp(zoom):.3f}"/></Velocity>')
    _ptz(host, user, password, "ContinuousMove", f"<ProfileToken>{token}</ProfileToken>{vel}{to}")
    if seconds:
        time.sleep(seconds)
        ptz_stop(host, user, password, token)


def ptz_stop(host, user, password, token=None):
    token = token or profile_token(host, user, password)
    _ptz(host, user, password, "Stop",
         f"<ProfileToken>{token}</ProfileToken><PanTilt>true</PanTilt><Zoom>true</Zoom>")


def ptz_status(host, user, password, token=None) -> dict:
    token = token or profile_token(host, user, password)
    xml = _ptz(host, user, password, "GetStatus", f"<ProfileToken>{token}</ProfileToken>")
    pos = re.search(r'<(?:\w+:)?PanTilt[^>]*x="([^"]+)"[^>]*y="([^"]+)"', xml)
    zoom = re.search(r'<(?:\w+:)?Zoom[^>]*x="([^"]+)"', xml)
    move = re.search(r"<(?:\w+:)?MoveStatus>.*?<(?:\w+:)?PanTilt>([^<]+)<", xml, re.S)
    return {"pan": float(pos.group(1)) if pos else None, "tilt": float(pos.group(2)) if pos else None,
            "zoom": float(zoom.group(1)) if zoom else None, "estado": move.group(1) if move else None}


def ptz_presets(host, user, password, token=None) -> list[dict]:
    token = token or profile_token(host, user, password)
    xml = _ptz(host, user, password, "GetPresets", f"<ProfileToken>{token}</ProfileToken>")
    out = []
    for tok, body in re.findall(r'<(?:\w+:)?Preset[^>]*token="([^"]+)"[^>]*>(.*?)</(?:\w+:)?Preset>', xml, re.S):
        name = re.search(r"<(?:\w+:)?Name>([^<]*)<", body)
        out.append({"token": tok, "nombre": name.group(1) if name else ""})
    return out


def ptz_goto_preset(host, user, password, preset_token, token=None):
    token = token or profile_token(host, user, password)
    _ptz(host, user, password, "GotoPreset",
         f"<ProfileToken>{token}</ProfileToken><PresetToken>{preset_token}</PresetToken>")


def ptz_set_preset(host, user, password, name, token=None) -> str:
    token = token or profile_token(host, user, password)
    xml = _ptz(host, user, password, "SetPreset",
               f"<ProfileToken>{token}</ProfileToken><PresetName>{name}</PresetName>")
    m = re.search(r"<(?:\w+:)?PresetToken>([^<]+)<", xml)
    return m.group(1) if m else ""


def ptz_home(host, user, password, token=None):
    token = token or profile_token(host, user, password)
    _ptz(host, user, password, "GotoHomePosition", f"<ProfileToken>{token}</ProfileToken>")


def ptz_info(host, user, password) -> dict:
    xml = _ptz(host, user, password, "GetNodes")
    g = lambda tag: (re.search(rf"<(?:\w+:)?{tag}>([^<]+)<", xml) or [None, None])[1]  # noqa: E731
    return {"nodo": g("Name"), "presets_max": int(g("MaximumNumberOfPresets") or 0),
            "home": g("HomeSupported") == "true",
            "zoom": "ZoomSpaces" in xml or "ZoomGenericSpace" in xml,
            "espacios": sorted(set(re.findall(r"tptz/(\w+Spaces/\w+)", xml)))}
