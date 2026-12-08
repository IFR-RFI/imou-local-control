"""Interfaz web local para la cámara (sin nube, sin apps): `imou --host IP web`.

Solo biblioteca estándar. Por defecto escucha en 127.0.0.1:8080. Si la expones a la red (--bind 0.0.0.0)
pide usuario/contraseña HTTP (los mismos de la cámara).
"""
from __future__ import annotations

import base64
import html
import json
import re
import threading
import time
import urllib.parse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import dvrip, onvif, rtsp, webforms

PAGE = """<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><title>{title}</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{{font-family:system-ui,sans-serif;margin:0;background:#f4f5f7;color:#1d2330}}
header{{background:#1d2330;color:#fff;padding:.8rem 1.2rem;display:flex;gap:1.2rem;align-items:center;flex-wrap:wrap}}
header a{{color:#cfd6e4;text-decoration:none}} header a:hover{{color:#fff}} header b{{margin-right:1rem}}
main{{padding:1.2rem;max-width:1100px;margin:auto}}
.card{{background:#fff;border-radius:8px;padding:1rem 1.2rem;margin-bottom:1rem;box-shadow:0 1px 3px #0001}}
table{{border-collapse:collapse;width:100%}} td,th{{padding:.35rem .5rem;border-bottom:1px solid #eee;text-align:left;font-size:.92rem}}
code,textarea{{font-family:ui-monospace,monospace;font-size:.85rem}} textarea{{width:100%;height:28rem}}
button,select,input{{font-size:.95rem;padding:.35rem .7rem}} .ok{{color:#0a7d32}} .bad{{color:#b3261e}}
img.live{{max-width:100%;border-radius:6px;background:#000}} .grid{{display:grid;grid-template-columns:1fr 1fr;gap:1rem}}
@media(max-width:800px){{.grid{{grid-template-columns:1fr}}}} .msg{{background:#e8f3ec;padding:.6rem;border-radius:6px}}
</style></head><body><header><b>📷 {title}</b><a href="/">Estado</a><a href="/live">En directo</a>
<a href="/all">Todas</a><a href="/settings">Ajustes</a><a href="/ptz">PTZ</a><a href="/recordings">Grabaciones</a><a href="/config">Configuración</a>{selector}</header>
<main>{msg}{body}</main></body></html>"""

QUICK = [  # (etiqueta, sección, ruta dentro de la tabla, tipo)
    ("Espejo horizontal", "VideoImageControl", "0.Mirror", bool),
    ("Voltear vertical", "VideoImageControl", "0.Flip", bool),
    ("Detección de movimiento", "MotionDetect", "0.Enable", bool),
    ("Grabar al detectar movimiento", "MotionDetect", "0.EventHandler.RecordEnable", bool),
    ("Detección inteligente (SMD)", "SmartMotionDetect", "0.Enable", bool),
    ("SMD: solo personas", "SmartMotionDetect", "0.ObjectTypes.Human", bool),
    ("Audio en el flujo principal", "Encode", "0.MainFormat.0.AudioEnable", bool),
    ("Sobrescribir SD cuando se llena", "MediaGlobal", "OverWrite", bool),
    ("Nube Imou (VSP_PaaS)", "VSP_PaaS", "Enable", bool),
    ("P2P (T2UServer)", "T2UServer", "Enable", bool),
    ("Zona horaria (1 = GMT+1)", "NTP", "TimeZone", int),
    ("Volumen micrófono (0-100)", "AudioInputVolume", "0", int),
    ("Nombre / ubicación (OSD)", "ChannelTitle", "0.Name", str),
    ("Mostrar nombre en el vídeo", "VideoWidget", "0.ChannelTitle.EncodeBlend", bool),
    ("Logo Imou en el vídeo", "VideoWidget", "0.CommonOsdEnable", bool),
    ("Fecha y hora en el vídeo", "VideoWidget", "0.TimeTitle.EncodeBlend", bool),
]


SETTINGS_TABS = [("/settings", "Rápidos"), ("/image", "Imagen y vídeo"), ("/s/image_adv", "Imagen avanzada"),
                 ("/s/recording", "Grabación"),
                 ("/s/audio", "Sonido"), ("/s/maintenance", "Mantenimiento y avisos"), ("/s/upload", "Subida FTP"), ("/s/email", "Correo"),
                 ("/s/deterrence", "Luz y sirena"),
                 ("/s/security", "Seguridad"), ("/masks", "Máscaras"), ("/zones", "Zonas")]


def local_ip_towards(host: str) -> str:
    """IP de este equipo tal como la ve la cámara (interfaz de salida hacia ella)."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((host, 9))
        return s.getsockname()[0]
    finally:
        s.close()


def ip_allowed(ip: str, entries) -> bool:
    import ipaddress
    for e in entries:
        try:
            if ipaddress.ip_address(ip) in ipaddress.ip_network(e, strict=False):
                return True
        except ValueError:
            pass
    return False


RESOLUTIONS = {"2560x1440": (2560, 1440), "1080P": (1920, 1080), "1_3M": (1280, 960), "720P": (1280, 720),
               "VGA": (640, 480), "640x360": (640, 360), "QVGA": (320, 240)}
DAYNIGHT = [("Brightness", "Automático (según la luz)"), ("Color", "Siempre en color"),
            ("BlackWhite", "Siempre en blanco y negro")]
BACKLIGHT = [("Off", "Desactivado"), ("Backlight", "Compensación de contraluz (BLC)"),
             ("GlareInhibition", "Antideslumbramiento (HLC)"), ("WideDynamic", "Amplio rango dinámico (WDR)")]


def res_size(name: str) -> tuple[int, int]:
    if name in RESOLUTIONS:
        return RESOLUTIONS[name]
    m = re.fullmatch(r"(\d+)x(\d+)", name)
    if not m:
        raise ValueError(f"resolución desconocida: {name}")
    return int(m.group(1)), int(m.group(2))


def res_label(name: str) -> str:
    w, h = res_size(name)
    return f"{w}×{h}" + (" (4 MP)" if (w, h) == (2560, 1440) else "")


def res_name(w: int, h: int, names) -> str:
    for n in names:
        try:
            if res_size(n) == (w, h):
                return n
        except ValueError:
            pass
    return f"{w}x{h}"


MASKS_JS = """
const box=document.getElementById('box'),img=box.querySelector('img'),divs=[];
M.forEach((m,i)=>{const d=document.createElement('div');d.style.cssText='position:absolute;background:#000b;'+
 'border:2px solid #ffeb3b;color:#ffeb3b;font:bold 14px sans-serif;padding:2px;box-sizing:border-box;pointer-events:none';
 d.textContent=i+1;box.appendChild(d);divs.push(d);document.getElementById('en'+i).checked=m.en;
 document.getElementById('en'+i).onchange=e=>{m.en=e.target.checked;draw()}});
function draw(){M.forEach((m,i)=>{const d=divs[i],r=m.r;d.style.display=m.en&&r[2]>r[0]&&r[3]>r[1]?'block':'none';
 d.style.left=r[0]/8192*100+'%';d.style.top=r[1]/8192*100+'%';d.style.width=(r[2]-r[0])/8192*100+'%';
 d.style.height=(r[3]-r[1])/8192*100+'%'})}
let start=null;
function pos(e){const b=img.getBoundingClientRect();return[Math.max(0,Math.min(8191,Math.round((e.clientX-b.left)/b.width*8191))),
 Math.max(0,Math.min(8191,Math.round((e.clientY-b.top)/b.height*8191)))]}
function cur(){return +document.querySelector('input[name=sel]:checked').value}
box.addEventListener('pointerdown',e=>{start=pos(e);e.preventDefault()});
box.addEventListener('pointermove',e=>{if(!start)return;const p=pos(e),m=M[cur()];
 m.r=[Math.min(start[0],p[0]),Math.min(start[1],p[1]),Math.max(start[0],p[0]),Math.max(start[1],p[1])];m.en=true;
 document.getElementById('en'+cur()).checked=true;draw()});
window.addEventListener('pointerup',()=>start=null);
function pack(){document.getElementById('covers').value=JSON.stringify(M)}
draw();
"""


def _get(obj, path):
    for p in path.split("."):
        obj = obj[int(p)] if isinstance(obj, list) else obj[p]
    return obj


def _set(obj, path, value):
    parts = path.split(".")
    for p in parts[:-1]:
        obj = obj[int(p)] if isinstance(obj, list) else obj[p]
    last = parts[-1]
    if isinstance(obj, list):
        obj[int(last)] = value
    else:
        obj[last] = value


def _port_open(host, port, timeout=2.0) -> bool:
    import socket
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class App:
    def __init__(self, hosts, user, password, backup_dir="local/backups"):
        self.hosts = [hosts] if isinstance(hosts, str) else list(hosts)
        self.user, self.password = user, password
        self.backup_dir = Path(backup_dir)
        self.lock = threading.Lock()  # una sesión DVRIP cada vez: la cámara admite pocas conexiones
        self.names: dict[str, str] = {}      # ip -> nombre (ChannelTitle)
        self.serials: dict[str, str] = {}    # serie -> ip
        self.uninitialized: list[str] = []   # "MODELO SERIE (IP)" de cámaras sin contraseña

    def label(self, host):
        n = self.names.get(host)
        return f"{n} ({host})" if n else host

    def _fetch_name(self, host):
        try:
            with self.lock, self.client(host) as c:
                self.names[host] = c.get_config("ChannelTitle")[0].get("Name") or ""
        except Exception:  # noqa: BLE001 — sin nombre se muestra la IP
            pass

    def rediscover(self):
        """Una ronda de descubrimiento: añade cámaras nuevas y sigue cambios de IP (por número de serie).
        Una cámara con cable y WiFi responde a veces por una IP y a veces por la otra: solo se cambia la IP
        conocida si ha dejado de responder."""
        from . import dhip
        found, uninit = {}, []
        for d in dhip.discover():
            if d.initialized:
                found.setdefault(d.serial, d.ip)
            else:
                uninit.append(f"{d.model} {d.serial} ({d.ip})")
        self.uninitialized = uninit
        for serial, ip in found.items():
            old = self.serials.get(serial)
            if old is None:
                self.serials[serial] = ip
                if ip not in self.hosts:
                    self.hosts.append(ip)
                    print(f"[web] cámara nueva: {serial} en {ip}")
                    self._fetch_name(ip)
            elif old != ip and not _port_open(old, 37777):
                self.hosts[self.hosts.index(old)] = ip
                self.serials[serial] = ip
                self.names.pop(old, None)
                self._fetch_name(ip)
                print(f"[web] {serial} cambió de IP: {old} -> {ip}")

    def start_rediscovery(self, every=300):
        def loop():
            while True:
                try:
                    self.rediscover()
                except Exception as e:  # noqa: BLE001 — un fallo de red no debe tumbar la web
                    print(f"[web] descubrimiento falló: {e}")
                time.sleep(every)
        threading.Thread(target=loop, daemon=True).start()

    def client(self, host):
        return dvrip.Client(host, self.user, self.password)

    def backup(self, name, table):
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        f = self.backup_dir / f"{name}-{datetime.now():%Y%m%d-%H%M%S}.json"
        f.write_text(json.dumps(table, indent=1, ensure_ascii=False))
        return f


def make_handler(app: App, require_auth: bool):
    esc = html.escape

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        # -- utilidades
        def _auth_ok(self):
            if not require_auth:
                return True
            h = self.headers.get("Authorization", "")
            if h.startswith("Basic "):
                u, _, p = base64.b64decode(h[6:]).decode("utf-8", "replace").partition(":")
                if u == app.user and p == app.password:
                    return True
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="imou"')
            self.end_headers()
            return False

        def _send(self, body, ctype="text/html; charset=utf-8", code=200):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _page(self, body, msg=""):
            m = f'<p class="msg">{esc(msg)}</p>' if msg else ""
            sel = ""
            if len(app.hosts) > 1:
                opts = "".join(f'<option value="{esc(h)}"{" selected" if h == self.cam else ""}>{esc(app.label(h))}</option>'
                               for h in app.hosts)
                sel = (f'<form action="/select" style="margin-left:auto"><select name="cam" onchange="this.form.submit()">'
                       f'{opts}</select></form>')
            if app.uninitialized:
                m += ('<p class="msg">Cámara sin inicializar en la red: ' + esc(", ".join(app.uninitialized))
                      + '. Ponle contraseña con <code>imou init MAC</code>.</p>')
            path = urllib.parse.urlparse(self.path).path
            if path in dict(SETTINGS_TABS):
                tabs = " · ".join(f"<b>{esc(l)}</b>" if p == path else f'<a href="{p}">{esc(l)}</a>'
                                  for p, l in SETTINGS_TABS)
                body = f'<div class="card" style="padding:.6rem 1rem">{tabs}</div>' + body
            self._send(PAGE.format(title=f"Cámara {esc(app.label(self.cam))}", body=body, msg=m, selector=sel))

        def _redirect(self, to):
            self.send_response(303)
            self.send_header("Location", to)
            self.end_headers()

        def _form(self):
            n = int(self.headers.get("Content-Length", 0))
            return {k: v[-1] for k, v in urllib.parse.parse_qs(self.rfile.read(n).decode(), keep_blank_values=True).items()}

        def _pick_cam(self):
            m = re.search(r"(?:^|;\s*)cam=([0-9.]+)", self.headers.get("Cookie", ""))
            self.cam = m.group(1) if m and m.group(1) in app.hosts else app.hosts[0]

        # -- GET
        def do_GET(self):
            if not self._auth_ok():
                return
            self._pick_cam()
            u = urllib.parse.urlparse(self.path)
            if u.path == "/select":
                cam = urllib.parse.parse_qs(u.query).get("cam", [""])[-1]
                self.send_response(303)
                if cam in app.hosts:
                    self.send_header("Set-Cookie", f"cam={cam}; Path=/; SameSite=Strict")
                back = urllib.parse.parse_qs(u.query).get("back", ["/"])[-1]
                self.send_header("Location", back if back.startswith("/") and not back.startswith("//") else "/")
                self.end_headers()
                return
            q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
            try:
                route = {"/": self.status, "/live": self.live, "/snapshot.jpg": self.snapshot,
                         "/settings": self.settings, "/recordings": self.recordings, "/config": self.config,
                         "/zones": self.zones, "/ptz": self.ptz, "/all": self.all_cams,
                         "/image": self.image, "/masks": self.masks}.get(u.path)
                if route:
                    route(q)
                elif u.path.startswith("/s/") and u.path[3:] in webforms.FORMS:
                    self.form_page(u.path[3:], q)
                else:
                    self._send("No encontrado", "text/plain", 404)
            except Exception as e:  # mostrar el error en vez de cortar la conexión
                self._page(f'<div class="card bad">Error: {esc(str(e))}</div>')

        def status(self, q):
            with app.lock, app.client(self.cam) as c:
                ver = c.result("magicBox.getSoftwareVersion")["version"]
                rows = {
                    "Modelo": c.result("magicBox.getDeviceType")["type"],
                    "Número de serie": c.result("magicBox.getSerialNo")["sn"],
                    "Firmware": f'{ver["Version"]} ({ver["BuildDate"]})',
                    "Hora de la cámara": c.result("global.getCurrentTime")["time"],
                    "WiFi (SSID)": c.get_config("WLan")["wlan0"]["SSID"] or "—",
                    "Señal WiFi": f'{c.result("netApp.getDevApInfo").get("rssi")} dBm',
                    "Nube Imou": "activada" if c.get_config("VSP_PaaS")["Enable"] else "desactivada",
                    "P2P": "activado" if c.get_config("T2UServer")["Enable"] else "desactivado",
                }
                ifs = c.result("netApp.getNetInterfaces")["netInterface"]
                net = c.get_config("Network")
                sto = (c.call("storage.getDeviceAllInfo").get("params") or {}).get("info") or []
            ifrows = "".join(f"<tr><td>{esc(i['Name'])}</td><td>{esc(i['PhysicalAddress'])}</td>"
                             f"<td>{esc(net.get(i['Name'], {}).get('IPAddress', ''))}</td><td>{esc(i['ConnStatus'])}</td></tr>"
                             for i in ifs)
            storows = ""
            for s in sto:
                for d in s.get("Detail", []):
                    tot, used = d["TotalBytes"], d["UsedBytes"]
                    storows += (f"<tr><td>{esc(s['Name'])}</td><td>{used/1e9:.1f} / {tot/1e9:.1f} GB "
                                f"({100*used/max(tot,1):.0f}%)</td><td>{esc(s['State'])}</td></tr>")
            body = ('<div class="grid"><div class="card"><h3>Dispositivo</h3><table>'
                    + "".join(f"<tr><th>{esc(k)}</th><td>{esc(str(v))}</td></tr>" for k, v in rows.items())
                    + '</table><form method="post" action="/action"><p><button name="do" value="timesync">'
                      'Sincronizar hora con este equipo</button> <button name="do" value="reboot" '
                      'onclick="return confirm(\'¿Reiniciar la cámara?\')">Reiniciar</button></p></form></div>'
                    + '<div class="card"><h3>Vista</h3><a href="/live"><img class="live" src="/snapshot.jpg"></a></div></div>'
                    + f'<div class="card"><h3>Red</h3><table><tr><th>Interfaz</th><th>MAC</th><th>IP</th><th>Estado</th></tr>{ifrows}</table></div>'
                    + f'<div class="card"><h3>Almacenamiento</h3><table>{storows or "<tr><td>Sin tarjeta</td></tr>"}</table></div>')
            self._page(body, q.get("msg", ""))

        def live(self, q):
            url = rtsp.live_url(self.cam)
            body = ('<div class="card"><h3>En directo (foto cada 2 s, 640×480)</h3>'
                    '<img class="live" id="v" src="/snapshot.jpg">'
                    f'<p>Vídeo completo (flujo principal, H.265) en VLC u otro reproductor: <code>{esc(url)}</code> '
                    '(usuario admin + tu contraseña).</p></div>'
                    '<script>setInterval(()=>{document.getElementById("v").src="/snapshot.jpg?t="+Date.now()},2000)</script>')
            self._page(body)

        def snapshot(self, q):
            import tempfile, os
            fd, path = tempfile.mkstemp(suffix=".jpg")
            os.close(fd)
            try:
                cam = q.get("cam") if q.get("cam") in app.hosts else self.cam
                onvif.snapshot(cam, app.user, app.password, path)
                self._send(Path(path).read_bytes(), "image/jpeg")
            finally:
                os.unlink(path)

        def settings(self, q):
            with app.lock, app.client(self.cam) as c:
                cache, rows = {}, ""
                for i, (label, sec, path, typ) in enumerate(QUICK):
                    try:
                        if sec not in cache:
                            cache[sec] = c.get_config(sec)
                        v = _get(cache[sec], path)
                    except Exception:
                        continue
                    if typ is bool:
                        field = (f'<select name="f{i}"><option value="1"{" selected" if v else ""}>Sí</option>'
                                 f'<option value="0"{"" if v else " selected"}>No</option></select>')
                    else:
                        field = f'<input name="f{i}" value="{esc(str(v))}">'
                    rows += f"<tr><td>{esc(label)}</td><td>{field}</td><td><code>{esc(sec)}.{esc(path)}</code></td></tr>"
            body = (f'<div class="card"><h3>Ajustes rápidos</h3><form method="post" action="/settings">'
                    f'<table>{rows}</table><p><button>Guardar cambios</button> '
                    '(antes de cada cambio se guarda copia en local/backups)</p></form></div>')
            self._page(body, q.get("msg", ""))

        def recordings(self, q):
            day = q.get("day")
            rows = ""
            with app.lock, app.client(self.cam) as c:
                if not day:  # hoy según la cámara (las grabaciones usan su hora local)
                    tz = c.get_config("NTP")["TimeZone"]
                    day = dvrip.camera_local_now(tz, dvrip.dst_active(c.get_config("Locales"), tz))[:10]
                obj = c.instance("mediaFileFind.factory.create")
                try:
                    cond = {"Channel": 0, "StartTime": f"{day} 00:00:00", "EndTime": f"{day} 23:59:59", "Types": ["dav"]}
                    if c.call("mediaFileFind.findFile", {"condition": cond}, obj, timeout=60).get("result"):
                        while True:
                            r = c.call("mediaFileFind.findNextFile", {"count": 100}, obj, timeout=60)
                            infos = (r.get("params") or {}).get("infos") or []
                            if not infos:
                                break
                            for f in infos:
                                url = rtsp.file_url(self.cam, f["FilePath"])
                                rows += (f"<tr><td>{esc(f['StartTime'][11:])}</td><td>{f['Duration']} s</td>"
                                         f"<td>{f['Length']/1e6:.1f} MB</td><td>{esc(','.join(f.get('Events') or []))}</td>"
                                         f"<td><code>{esc(url)}</code></td></tr>")
                finally:
                    c.call("mediaFileFind.close", None, obj)
                    c.call("mediaFileFind.destroy", None, obj)
            prev = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
            nxt = (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
            body = (f'<div class="card"><h3>Grabaciones del {esc(day)}</h3>'
                    f'<p><a href="?day={prev}">◀ {prev}</a> · <a href="?day={nxt}">{nxt} ▶</a> · '
                    f'<form style="display:inline"><input type="date" name="day" value="{esc(day)}"><button>Ir</button></form></p>'
                    '<p>Ábrelas en VLC con la URL (usuario admin + contraseña), o guárdalas con '
                    '<code>imou record salida.mp4 --path RUTA</code>.</p>'
                    f'<table><tr><th>Inicio</th><th>Duración</th><th>Tamaño</th><th>Evento</th><th>RTSP</th></tr>'
                    f'{rows or "<tr><td colspan=5>Sin grabaciones ese día</td></tr>"}</table></div>')
            self._page(body)

        def zones(self, q):
            """Zonas de detección de movimiento: cuadrícula 22×18 sobre la imagen. Cada fila de Region es una
            máscara de 22 bits; bit 0 = columna izquierda (convención Dahua)."""
            w = int(q.get("w", 0))
            with app.lock, app.client(self.cam) as c:
                md = c.get_config("MotionDetect")[0]
            wins = md["MotionDetectWindow"]
            win = wins[w]
            rows = win["Region"]
            cells = "".join(f'<div class="z{" on" if rows[r] >> col & 1 else ""}"></div>'
                            for r in range(18) for col in range(22))
            tabs = " ".join(
                (f"<b>{esc(x.get('Name', f'Zona {i+1}'))}</b>" if i == w else
                 f'<a href="/zones?w={i}">{esc(x.get("Name", f"Zona {i+1}"))}</a>')
                + (" ●" if any(x["Region"]) else "") for i, x in enumerate(wins))
            body = f"""<div class="card"><h3>Zonas de detección de movimiento</h3>
<p>{tabs} &nbsp;·&nbsp; Detección: <b class="{'ok' if md.get('Enable') else 'bad'}">
{'activada' if md.get('Enable') else 'desactivada'}</b>. Pulsa o arrastra sobre la imagen para marcar las celdas
que vigila esta zona (rojo = vigilada). ● = zona con celdas.</p>
<div style="position:relative;display:inline-block;max-width:100%">
<img class="live" src="/snapshot.jpg" style="display:block;width:100%;min-width:320px">
<div id="g" style="position:absolute;inset:0;display:grid;grid-template-columns:repeat(22,1fr);
grid-template-rows:repeat(18,1fr);user-select:none;touch-action:none">{cells}</div></div>
<form method="post" action="/zones?w={w}" onsubmit="pack()">
<p><button type="button" onclick="all_(1)">Todo</button> <button type="button" onclick="all_(0)">Nada</button>
<button type="button" onclick="inv()">Invertir</button></p>
<p>Sensibilidad (0-100, más = detecta cambios más pequeños)
<input name="Sensitive" type="number" min="0" max="100" value="{int(win.get('Sensitive', 60))}">
&nbsp; Umbral (% de área que debe cambiar, 0-100)
<input name="Threshold" type="number" min="0" max="100" value="{int(win.get('Threshold', 8))}"></p>
<input type="hidden" name="rows" id="rows"><p><button>Guardar zona</button>
(se guarda copia de MotionDetect en local/backups)</p></form></div>
<style>.z{{border:1px solid #fff3}} .z.on{{background:#e5393566}}</style>
<script>
const cs=[...document.querySelectorAll('#g .z')];let paint=null;
const g=document.getElementById('g');
function cellAt(e){{const el=document.elementFromPoint(e.clientX,e.clientY);return el&&el.classList.contains('z')?el:null}}
g.addEventListener('pointerdown',e=>{{const c=cellAt(e);if(!c)return;paint=!c.classList.contains('on');
c.classList.toggle('on',paint);e.preventDefault()}});
g.addEventListener('pointermove',e=>{{if(paint===null)return;const c=cellAt(e);if(c)c.classList.toggle('on',paint)}});
window.addEventListener('pointerup',()=>paint=null);
function all_(v){{cs.forEach(c=>c.classList.toggle('on',!!v))}}
function inv(){{cs.forEach(c=>c.classList.toggle('on'))}}
function pack(){{const r=[];for(let i=0;i<18;i++){{let m=0;for(let j=0;j<22;j++)if(cs[i*22+j].classList.contains('on'))m+=2**j;r.push(m)}}
document.getElementById('rows').value=JSON.stringify(r)}}
</script>"""
            self._page(body, q.get("msg", ""))

        def ptz(self, q):
            from . import ptz as ptzmod
            try:
                with app.lock, ptzmod.PTZ(self.cam, app.user, app.password) as p:
                    info = p.info()
                    try:
                        presets = p.presets()
                    except Exception:  # noqa: BLE001 — muchas cámaras no tienen presets
                        presets = []
            except Exception as e:  # noqa: BLE001
                self._page(f'<div class="card"><h3>PTZ</h3><p class="bad">Sin PTZ: {esc(str(e))}</p></div>')
                return
            fixed = info.get("vía") == "onvif" and not info.get("presets_max") and not info.get("zoom")
            warn = ('<p class="bad">Parece una cámara <b>fija</b>: expone un PTZ ONVIF genérico sin motor. '
                    'Los botones no harán nada.</p>' if fixed else "")
            b = lambda d, label: (f'<button name="dir" value="{d}" style="width:3.2rem;height:3.2rem;'  # noqa: E731
                                  f'font-size:1.3rem">{label}</button>')
            pad = (f'<form method="post" action="/ptz"><input type="hidden" name="do" value="move">'
                   f'<div style="display:grid;grid-template-columns:repeat(3,3.4rem);gap:.3rem">'
                   f'{b("upleft","↖")}{b("up","↑")}{b("upright","↗")}{b("left","←")}'
                   f'<span></span>{b("right","→")}{b("downleft","↙")}{b("down","↓")}{b("downright","↘")}</div>'
                   f'<p><button name="dir" value="zoomin">Zoom +</button> '
                   f'<button name="dir" value="zoomout">Zoom −</button></p>'
                   f'<p>Velocidad <input name="speed" type="number" step="0.1" min="0.1" max="1" value="0.5"> '
                   f'Duración (s) <input name="seconds" type="number" step="0.1" min="0.1" max="5" value="0.5"></p>'
                   f'</form>')
            plist = "".join(
                f'<form method="post" action="/ptz" style="display:inline"><input type="hidden" name="do" '
                f'value="goto"><button name="preset" value="{esc(str(x["id"]))}">{esc(x["nombre"] or str(x["id"]))}'
                f'</button></form> ' for x in presets) or "<i>ninguno</i>"
            save = ('<form method="post" action="/ptz"><input type="hidden" name="do" value="save">'
                    'Guardar posición actual como preset nº <input name="preset" type="number" min="1" max="255" '
                    'value="1" style="width:5rem"> nombre <input name="name"> <button>Guardar</button></form>')
            body = (f'<div class="grid"><div class="card"><h3>PTZ (vía {esc(info.get("vía", "?"))})</h3>{warn}{pad}'
                    f'<h4>Posiciones guardadas</h4><p>{plist}</p>{save}</div>'
                    f'<div class="card"><img class="live" id="v" src="/snapshot.jpg"></div></div>'
                    '<script>setInterval(()=>{document.getElementById("v").src="/snapshot.jpg?"+Date.now()},1500)</script>')
            self._page(body, q.get("msg", ""))

        # ---------------------------------------------------------------- Todas
        def all_cams(self, q):
            from .cli import health_check
            cards = ""
            for h in list(app.hosts):
                with app.lock:
                    r = health_check(h, app.user, app.password)
                ok = not r["problemas"]
                estado = ('<b class="ok">OK</b>' if ok else
                          '<b class="bad">' + "<br>".join(esc(p) for p in r["problemas"]) + "</b>")
                datos = "<br>".join(f"{esc(k)}: {esc(str(v))}" for k, v in r["datos"].items())
                back = urllib.parse.quote("/live")
                cards += (f'<div class="card"><h3 style="margin-top:0">{esc(r["nombre"])} '
                          f'<small style="color:#888">{esc(h)}</small></h3>'
                          f'<a href="/select?cam={esc(h)}&back={back}"><img class="live" '
                          f'src="/snapshot.jpg?cam={esc(h)}&t={time.time():.0f}"></a>'
                          f'<p>{estado}</p><p style="font-size:.85rem;color:#555">{datos}</p>'
                          f'<p><a href="/select?cam={esc(h)}&back=/">Abrir</a></p></div>')
            body = ('<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:1rem">'
                    f'{cards}</div><p style="color:#666">Mismas comprobaciones que <code>imou health</code>: hora, NTP, '
                    'horario de verano, microSD, nube/P2P y detección.</p>')
            self._page(body, q.get("msg", ""))

        # ------------------------------------------------------- Imagen y vídeo
        def _image_state(self, c):
            pd = c.result("magicBox.getProductDefinition")["definition"]
            lim = pd.get("EncodingResolutionLimit") or [list(RESOLUTIONS)[:4], list(RESOLUTIONS)[4:]]
            st = {"pd_main": lim[0] or [], "pd_extra": (lim[1] if len(lim) > 1 else None) or [],
                  "maxbr": int(pd.get("MaxMainStreamBitrate", 4096))}
            vm = c.get_config("VideoInMode")[0]
            st["prof"] = vm.get("Config", [0])[0] if vm.get("Mode", 0) == 0 else 0
            for n in ("VideoColor", "VideoInSharpness", "VideoInDayNight", "VideoInBacklight",
                      "VideoImageControl", "Encode"):
                st[n] = c.get_config(n)
            return st

        def image(self, q):
            with app.lock, app.client(self.cam) as c:
                st = self._image_state(c)
            p = st["prof"]
            col, sh = st["VideoColor"][0][p], st["VideoInSharpness"][0][p]
            dn, bl = st["VideoInDayNight"][0][p], st["VideoInBacklight"][0][p]
            ic = st["VideoImageControl"][0]
            mv, ev = st["Encode"][0]["MainFormat"][0]["Video"], st["Encode"][0]["ExtraFormat"][0]["Video"]

            def rng(name, val, lo=0, hi=100):
                return (f'<input type="range" name="{name}" min="{lo}" max="{hi}" value="{int(val)}" '
                        f'oninput="this.nextElementSibling.textContent=this.value"> <span>{int(val)}</span>')

            def sel(name, cur, options):
                opts = list(options)
                if cur not in [o[0] for o in opts]:
                    opts.append((cur, f"{cur} (actual)"))
                return (f'<select name="{name}">' + "".join(
                    f'<option value="{esc(str(v))}"{" selected" if v == cur else ""}>{esc(str(l))}</option>'
                    for v, l in opts) + "</select>")

            def res_opts(names):
                return [(n, f"{res_label(n)}") for n in names]

            cur_main = res_name(mv["Width"], mv["Height"], st["pd_main"])
            cur_extra = res_name(ev["Width"], ev["Height"], st["pd_extra"])
            brs_main = [(b, f"{b} kbps") for b in (256, 512, 768, 1024, 1536, 2048, 3072, 4096) if b <= st["maxbr"]]
            brs_extra = [(b, f"{b} kbps") for b in (128, 256, 384, 512, 768, 1024)]
            fps = [(f, str(f)) for f in range(1, 26)]
            chk = lambda n, v: f'<input type="checkbox" name="{n}" value="1"{" checked" if v else ""}>'  # noqa: E731
            body = f"""<form method="post" action="/image"><div class="grid">
<div class="card"><h3>Imagen</h3><table>
<tr><td>Brillo</td><td>{rng("c_Brightness", col["Brightness"])}</td></tr>
<tr><td>Contraste</td><td>{rng("c_Contrast", col["Contrast"])}</td></tr>
<tr><td>Saturación</td><td>{rng("c_Saturation", col["Saturation"])}</td></tr>
<tr><td>Nitidez</td><td>{rng("s_Sharpness", sh["Sharpness"])}</td></tr>
<tr><td>Día / noche</td><td>{sel("dn_Mode", dn["Mode"], DAYNIGHT)}</td></tr>
<tr><td>Sensibilidad día/noche</td><td>{sel("dn_Sensitivity", dn["Sensitivity"], [(1, "1 baja"), (2, "2 media"), (3, "3 alta")])}</td></tr>
<tr><td>Retardo del cambio (s)</td><td>{sel("dn_Delay", dn["Delay"], [(d, str(d)) for d in range(2, 11)])}</td></tr>
<tr><td>Contraluz</td><td>{sel("bl_Mode", bl["Mode"], BACKLIGHT)}</td></tr>
<tr><td>Espejo / volteo</td><td>{chk("ic_Mirror", ic["Mirror"])} espejo &nbsp; {chk("ic_Flip", ic["Flip"])} volteo</td></tr>
</table><p style="color:#666;font-size:.85rem">Perfil de imagen activo: {p} (VideoInMode). Los valores de fábrica son 50.</p></div>
<div class="card"><h3>Vídeo</h3><table>
<tr><th colspan="2">Flujo principal (grabación, RTSP subtype=0)</th></tr>
<tr><td>Resolución</td><td>{sel("m_res", cur_main, res_opts(st["pd_main"]))}</td></tr>
<tr><td>Fotogramas/s</td><td>{sel("m_fps", mv["FPS"], fps)}</td></tr>
<tr><td>Tasa de bits</td><td>{sel("m_br", mv["BitRate"], brs_main)}</td></tr>
<tr><td>Control</td><td>{sel("m_brc", mv["BitRateControl"], [("CBR", "CBR (constante)"), ("VBR", "VBR (variable)")])}</td></tr>
<tr><td>Códec</td><td>{sel("m_codec", mv["Compression"], [("H.265", "H.265 (menos espacio)"), ("H.264", "H.264 (más compatible)")])}</td></tr>
<tr><th colspan="2">Flujo secundario (vista rápida, subtype=1)</th></tr>
<tr><td>Resolución</td><td>{sel("e_res", cur_extra, res_opts(st["pd_extra"]))}</td></tr>
<tr><td>Fotogramas/s</td><td>{sel("e_fps", ev["FPS"], fps)}</td></tr>
<tr><td>Tasa de bits</td><td>{sel("e_br", ev["BitRate"], brs_extra)}</td></tr>
</table><p style="color:#666;font-size:.85rem">Más resolución y tasa de bits = mejor imagen pero la microSD guarda
menos horas. Cambiar el vídeo reinicia el flujo unos segundos.</p></div></div>
<p><button>Guardar</button> (copia de cada sección en local/backups; se relee y se avisa si la cámara ajusta algo)</p></form>"""
            self._page(body, q.get("msg", ""))

        # -------------------------------------------------------------- Máscaras
        def masks(self, q):
            with app.lock, app.client(self.cam) as c:
                covers = c.get_config("VideoWidget")[0]["Covers"]
            data = [{"en": bool(cv.get("EncodeBlend")), "r": cv.get("Rect", [0, 0, 0, 0])} for cv in covers]
            radios = " ".join(f'<label><input type="radio" name="sel" value="{i}"{" checked" if i == 0 else ""}> '
                              f'Máscara {i + 1}</label> <label><input type="checkbox" id="en{i}"> activa</label> '
                              f'&nbsp;&nbsp;' for i in range(len(covers)))
            body = ('<div class="card"><h3>Máscaras de privacidad</h3>'
                    '<p>Elige una máscara y <b>arrastra sobre la imagen</b> para dibujar el rectángulo que se tapará '
                    'en el vídeo y las grabaciones. Desmarca "activa" para quitarla.</p>'
                    f'<p>{radios}</p>'
                    '<div id="box" style="position:relative;display:inline-block;max-width:100%;cursor:crosshair;'
                    'user-select:none;touch-action:none"><img class="live" src="/snapshot.jpg" '
                    'style="display:block;width:100%;min-width:320px" draggable="false"></div>'
                    '<form method="post" action="/masks" onsubmit="pack()"><input type="hidden" name="covers" '
                    'id="covers"><p><button>Guardar máscaras</button> (copia de VideoWidget en local/backups)</p></form>'
                    '<p style="color:#666;font-size:.85rem">La vista previa es la foto ONVIF: en algunos modelos '
                    '(IPC-F42) esa foto no lleva los textos ni las máscaras aunque sí salgan en el vídeo.</p></div>'
                    '<script>const M=' + json.dumps(data) + ';' + MASKS_JS + '</script>')
            self._page(body, q.get("msg", ""))

        def form_page(self, name, q):
            form = webforms.FORMS[name]
            with app.lock, app.client(self.cam) as c:
                tables = webforms.load(c, form)
            self._page(f'<h2 style="margin:.2rem 0 1rem">{esc(form["title"])}</h2>'
                       + webforms.render(form, tables, f"/s/{name}"), q.get("msg", ""))

        def _save_form(self, name, f) -> str:
            form = webforms.FORMS[name]
            with app.lock, app.client(self.cam) as c:
                tables = webforms.load(c, form)
                new = webforms.apply(form, tables, f)
                af = new.get("AccessFilter")
                if af and af.get("Enable") and af != tables["AccessFilter"]:
                    me = local_ip_towards(self.cam)
                    if not ip_allowed(me, af.get("TrustList", [])):
                        raise ValueError(f"No activo la lista: no incluye la IP de este equipo ({me}) y "
                                         "perderías el acceso. Añádela a la lista.")
                changed = [s for s in new if new[s] != tables[s]]
                for s in changed:
                    app.backup(s, tables[s])
                    c.set_config(s, new[s])
                adjusted = [s for s in changed if c.get_config(s) != new[s]]
            if not changed:
                return "Sin cambios"
            msg = "Guardado: " + ", ".join(changed)
            if adjusted:
                msg += ". OJO: la cámara ajustó valores en " + ", ".join(adjusted) + " (revisa la página)"
            return msg

        def config(self, q):
            from .cli import CONFIG_NAMES
            name = q.get("name", "")
            opts = "".join(f'<option{" selected" if n == name else ""}>{n}</option>' for n in CONFIG_NAMES)
            editor = ""
            if name:
                with app.lock, app.client(self.cam) as c:
                    t = c.get_config(name)
                editor = (f'<form method="post" action="/config?name={esc(name)}"><textarea name="json">'
                          f'{esc(json.dumps(t, indent=2, ensure_ascii=False))}</textarea>'
                          '<p><button onclick="return confirm(\'¿Guardar en la cámara?\')">Guardar en la cámara</button> '
                          '(se guarda copia previa en local/backups)</p></form>')
            body = (f'<div class="card"><h3>Editor de configuración (avanzado)</h3><form>'
                    f'<select name="name">{opts}</select> <button>Abrir</button></form>{editor}'
                    '<p>Ojo: aquí se ven las claves WiFi y otros secretos en claro.</p></div>')
            self._page(body, q.get("msg", ""))

        # -- POST
        def _save_image(self, f) -> str:
            def num(k, lo, hi):
                v = int(f[k])
                if not lo <= v <= hi:
                    raise ValueError(f"{k} fuera de {lo}-{hi}")
                return v

            def choice(k, options):
                if f[k] not in options:
                    raise ValueError(f"valor no válido para {k}: {f[k]}")
                return f[k]

            with app.lock, app.client(self.cam) as c:
                st = self._image_state(c)
                p = st["prof"]
                new = {n: json.loads(json.dumps(st[n])) for n in
                       ("VideoColor", "VideoInSharpness", "VideoInDayNight", "VideoInBacklight", "VideoImageControl",
                        "Encode")}
                col = new["VideoColor"][0][p]
                for k in ("Brightness", "Contrast", "Saturation"):
                    col[k] = num("c_" + k, 0, 100)
                new["VideoInSharpness"][0][p]["Sharpness"] = num("s_Sharpness", 0, 100)
                dn = new["VideoInDayNight"][0][p]
                dn["Mode"] = choice("dn_Mode", [m for m, _ in DAYNIGHT])
                dn["Sensitivity"], dn["Delay"] = num("dn_Sensitivity", 1, 3), num("dn_Delay", 2, 10)
                new["VideoInBacklight"][0][p]["Mode"] = choice("bl_Mode", [m for m, _ in BACKLIGHT])
                ic = new["VideoImageControl"][0]
                ic["Mirror"], ic["Flip"] = f.get("ic_Mirror") == "1", f.get("ic_Flip") == "1"
                enc = new["Encode"][0]
                mv0 = enc["MainFormat"][0]["Video"]
                ev0 = enc["ExtraFormat"][0]["Video"]
                m_res = f["m_res"]
                if m_res not in st["pd_main"] and m_res != res_name(mv0["Width"], mv0["Height"], st["pd_main"]):
                    raise ValueError(f"resolución principal no admitida: {m_res}")
                e_res = f["e_res"]
                if e_res not in st["pd_extra"] and e_res != res_name(ev0["Width"], ev0["Height"], st["pd_extra"]):
                    raise ValueError(f"resolución secundaria no admitida: {e_res}")
                main = {"FPS": num("m_fps", 1, 25), "BitRate": num("m_br", 64, st["maxbr"]),
                        "BitRateControl": choice("m_brc", ["CBR", "VBR"]), "Compression": choice("m_codec", ["H.265", "H.264"])}
                extra = {"FPS": num("e_fps", 1, 25), "BitRate": num("e_br", 32, 2048)}
                for key, res, vals, names in (("MainFormat", m_res, main, st["pd_main"]),
                                              ("ExtraFormat", e_res, extra, st["pd_extra"])):
                    for fmt in enc[key]:
                        v = fmt["Video"]
                        if res != res_name(v["Width"], v["Height"], names):
                            v["Width"], v["Height"] = res_size(res)
                            v["CustomResolutionName"] = res
                        v.update(vals)
                changed, adjusted = [], []
                for n, table in new.items():
                    if table != st[n]:
                        app.backup(n, st[n])
                        c.set_config(n, table)
                        changed.append(n)
                for n in changed:
                    if c.get_config(n) != new[n]:
                        adjusted.append(n)
            if not changed:
                return "Sin cambios"
            msg = "Guardado: " + ", ".join(changed)
            if adjusted:
                msg += ". OJO: la cámara ajustó valores en " + ", ".join(adjusted) + " (revisa la página)"
            return msg

        def do_POST(self):
            if not self._auth_ok():
                return
            self._pick_cam()
            u = urllib.parse.urlparse(self.path)
            q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
            f = self._form()
            try:
                if u.path.startswith("/s/") and u.path[3:] in webforms.FORMS:
                    msg = self._save_form(u.path[3:], f)
                    self._redirect(u.path + "?msg=" + urllib.parse.quote(msg))
                elif u.path == "/settings":
                    changed = []
                    with app.lock, app.client(self.cam) as c:
                        tables = {}
                        for i, (label, sec, path, typ) in enumerate(QUICK):
                            if f"f{i}" not in f:
                                continue
                            if sec not in tables:
                                tables[sec] = c.get_config(sec)
                            new = (f[f"f{i}"] == "1") if typ is bool else typ(f[f"f{i}"])
                            if _get(tables[sec], path) != new:
                                if not any(ch[0] == sec for ch in changed):
                                    app.backup(sec, json.loads(json.dumps(tables[sec])))
                                _set(tables[sec], path, new)
                                changed.append((sec, label))
                        for sec in {s for s, _ in changed}:
                            c.set_config(sec, tables[sec])
                    msg = ("Guardado: " + ", ".join(l for _, l in changed)) if changed else "Sin cambios"
                    self._redirect("/settings?msg=" + urllib.parse.quote(msg))
                elif u.path == "/image":
                    msg = self._save_image(f)
                    self._redirect("/image?msg=" + urllib.parse.quote(msg))
                elif u.path == "/masks":
                    covers_in = json.loads(f["covers"])
                    with app.lock, app.client(self.cam) as c:
                        vw = c.get_config("VideoWidget")
                        covers = vw[0]["Covers"]
                        if not isinstance(covers_in, list) or len(covers_in) != len(covers):
                            raise ValueError("número de máscaras incorrecto")
                        for cv, m in zip(covers, covers_in):
                            r = [int(x) for x in m["r"]]
                            if len(r) != 4 or not all(0 <= x <= 8191 for x in r):
                                raise ValueError("rectángulo fuera de 0-8191")
                            en = bool(m["en"]) and r[2] > r[0] and r[3] > r[1]
                            cv["Rect"], cv["EncodeBlend"], cv["PreviewBlend"] = r, en, en
                        old = c.get_config("VideoWidget")
                        if old != vw:
                            app.backup("VideoWidget", old)
                            c.set_config("VideoWidget", vw)
                            msg = "Máscaras guardadas: " + (", ".join(
                                str(i + 1) for i, cv in enumerate(covers) if cv["EncodeBlend"]) or "ninguna activa")
                        else:
                            msg = "Sin cambios"
                    self._redirect("/masks?msg=" + urllib.parse.quote(msg))
                elif u.path == "/ptz":
                    from . import ptz as ptzmod
                    with app.lock, ptzmod.PTZ(self.cam, app.user, app.password) as p:
                        do = f.get("do")
                        if do == "move":
                            sp = min(1.0, max(0.1, float(f.get("speed", 0.5))))
                            sec = min(5.0, max(0.1, float(f.get("seconds", 0.5))))
                            p.move(f["dir"], sp, sec)
                            msg = f"Movido {f['dir']}"
                        elif do == "goto":
                            p.goto(f["preset"]); msg = f"Yendo a {f['preset']}"
                        elif do == "save":
                            p.save(int(f["preset"]), f.get("name", "")); msg = f"Guardado preset {f['preset']}"
                        else:
                            msg = "Acción desconocida"
                    self._redirect("/ptz?msg=" + urllib.parse.quote(msg))
                elif u.path == "/zones":
                    w = int(q.get("w", 0))
                    rows = json.loads(f["rows"])
                    if (not isinstance(rows, list) or len(rows) != 18
                            or not all(isinstance(v, int) and 0 <= v < 1 << 22 for v in rows)):
                        raise ValueError("cuadrícula no válida")
                    sens, thr = int(f["Sensitive"]), int(f["Threshold"])
                    if not (0 <= sens <= 100 and 0 <= thr <= 100):
                        raise ValueError("sensibilidad/umbral fuera de 0-100")
                    with app.lock, app.client(self.cam) as c:
                        md = c.get_config("MotionDetect")
                        app.backup("MotionDetect", json.loads(json.dumps(md)))
                        win = md[0]["MotionDetectWindow"][w]
                        win["Region"], win["Sensitive"], win["Threshold"] = rows, sens, thr
                        c.set_config("MotionDetect", md)
                    self._redirect(f"/zones?w={w}&msg=" + urllib.parse.quote("Zona guardada"))
                elif u.path == "/config":
                    name = q["name"]
                    new = json.loads(f["json"])
                    with app.lock, app.client(self.cam) as c:
                        app.backup(name, c.get_config(name))
                        c.set_config(name, new)
                    self._redirect(f"/config?name={urllib.parse.quote(name)}&msg=Guardado")
                elif u.path == "/action":
                    with app.lock, app.client(self.cam) as c:
                        if f.get("do") == "timesync":
                            tz = c.get_config("NTP")["TimeZone"]
                            t = dvrip.camera_local_now(tz, dvrip.dst_active(c.get_config("Locales"), tz))
                            r = c.call("global.setCurrentTime", {"time": t, "tolerance": 5})
                            msg = f"Hora enviada: {t} ({'OK' if r.get('result') else r.get('error')})"
                        elif f.get("do") == "reboot":
                            c.call("magicBox.reboot")
                            msg = "Reiniciando la cámara (tarda ~1 min)"
                        else:
                            msg = "Acción desconocida"
                    self._redirect("/?msg=" + urllib.parse.quote(msg))
                else:
                    self._send("No encontrado", "text/plain", 404)
            except Exception as e:
                self._page(f'<div class="card bad">Error: {esc(str(e))}</div>')

    return H


def serve(hosts, user, password, bind="127.0.0.1", port=8080, serials=None, rediscover_every=0):
    app = App(hosts, user, password)
    app.serials = dict(serials or {})
    for h in app.hosts:
        app._fetch_name(h)
    if rediscover_every:
        app.start_rediscovery(rediscover_every)
    host = ", ".join(app.hosts)
    require_auth = bind not in ("127.0.0.1", "localhost", "::1")
    srv = ThreadingHTTPServer((bind, port), make_handler(app, require_auth))
    print(f"Interfaz web en http://{bind}:{port}/  (cámara {host})" + ("  [requiere usuario/contraseña]" if require_auth else ""))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
