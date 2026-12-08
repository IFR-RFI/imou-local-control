"""Local web UI for the camera (no cloud, no apps): `imou --host IP web`.

Standard library only. Listens on 127.0.0.1:8080 by default. If you expose it to the network (--bind 0.0.0.0)
it asks for HTTP user/password (the camera's own).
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

PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>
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
</style></head><body><header><b>📷 {title}</b><a href="/">Status</a><a href="/live">Live</a>
<a href="/all">All</a><a href="/settings">Settings</a><a href="/ptz">PTZ</a><a href="/recordings">Recordings</a><a href="/config">Configuration</a>{selector}</header>
<main>{msg}{body}</main></body></html>"""

QUICK = [  # (label, section, path within the table, type)
    ("Horizontal mirror", "VideoImageControl", "0.Mirror", bool),
    ("Vertical flip", "VideoImageControl", "0.Flip", bool),
    ("Motion detection", "MotionDetect", "0.Enable", bool),
    ("Record on motion detection", "MotionDetect", "0.EventHandler.RecordEnable", bool),
    ("Smart motion detection (SMD)", "SmartMotionDetect", "0.Enable", bool),
    ("SMD: people only", "SmartMotionDetect", "0.ObjectTypes.Human", bool),
    ("Audio in main stream", "Encode", "0.MainFormat.0.AudioEnable", bool),
    ("Overwrite SD when full", "MediaGlobal", "OverWrite", bool),
    ("Imou cloud (VSP_PaaS)", "VSP_PaaS", "Enable", bool),
    ("P2P (T2UServer)", "T2UServer", "Enable", bool),
    ("Time zone (1 = GMT+1)", "NTP", "TimeZone", int),
    ("Microphone volume (0-100)", "AudioInputVolume", "0", int),
    ("Name / location (OSD)", "ChannelTitle", "0.Name", str),
    ("Show name in video", "VideoWidget", "0.ChannelTitle.EncodeBlend", bool),
    ("Imou logo in video", "VideoWidget", "0.CommonOsdEnable", bool),
    ("Date and time in video", "VideoWidget", "0.TimeTitle.EncodeBlend", bool),
]


SETTINGS_TABS = [("/settings", "Quick"), ("/image", "Image & video"), ("/s/image_adv", "Advanced image"),
                 ("/s/recording", "Recording"),
                 ("/s/audio", "Sound"), ("/s/maintenance", "Maintenance & alerts"), ("/s/upload", "FTP upload"), ("/s/email", "Email"),
                 ("/s/deterrence", "Light & siren"),
                 ("/s/security", "Security"), ("/masks", "Masks"), ("/zones", "Zones")]


def local_ip_towards(host: str) -> str:
    """This machine's IP as the camera sees it (outgoing interface towards it)."""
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
DAYNIGHT = [("Brightness", "Automatic (based on light)"), ("Color", "Always in color"),
            ("BlackWhite", "Always black and white")]
BACKLIGHT = [("Off", "Off"), ("Backlight", "Backlight compensation (BLC)"),
             ("GlareInhibition", "Glare inhibition (HLC)"), ("WideDynamic", "Wide dynamic range (WDR)")]


def res_size(name: str) -> tuple[int, int]:
    if name in RESOLUTIONS:
        return RESOLUTIONS[name]
    m = re.fullmatch(r"(\d+)x(\d+)", name)
    if not m:
        raise ValueError(f"unknown resolution: {name}")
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
        self.lock = threading.Lock()  # one DVRIP session at a time: the camera supports few connections
        self.names: dict[str, str] = {}      # ip -> nombre (ChannelTitle)
        self.serials: dict[str, str] = {}    # serie -> ip
        self.uninitialized: list[str] = []   # "MODEL SERIAL (IP)" of cameras without a password

    def label(self, host):
        n = self.names.get(host)
        return f"{n} ({host})" if n else host

    def _fetch_name(self, host):
        try:
            with self.lock, self.client(host) as c:
                self.names[host] = c.get_config("ChannelTitle")[0].get("Name") or ""
        except Exception:  # noqa: BLE001 — without a name the IP is shown
            pass

    def rediscover(self):
        """One discovery round: adds new cameras and follows IP changes (by serial number).
        A camera with cable and WiFi sometimes answers on one IP and sometimes on the other: the known IP
        is only changed if it has stopped responding."""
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
                    print(f"[web] new camera: {serial} at {ip}")
                    self._fetch_name(ip)
            elif old != ip and not _port_open(old, 37777):
                self.hosts[self.hosts.index(old)] = ip
                self.serials[serial] = ip
                self.names.pop(old, None)
                self._fetch_name(ip)
                print(f"[web] {serial} changed IP: {old} -> {ip}")

    def start_rediscovery(self, every=300):
        def loop():
            while True:
                try:
                    self.rediscover()
                except Exception as e:  # noqa: BLE001 — a network error must not take down the web UI
                    print(f"[web] discovery failed: {e}")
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
                m += ('<p class="msg">Camera not initialized on the network: ' + esc(", ".join(app.uninitialized))
                      + '. Set a password with <code>imou init MAC</code>.</p>')
            path = urllib.parse.urlparse(self.path).path
            if path in dict(SETTINGS_TABS):
                tabs = " · ".join(f"<b>{esc(l)}</b>" if p == path else f'<a href="{p}">{esc(l)}</a>'
                                  for p, l in SETTINGS_TABS)
                body = f'<div class="card" style="padding:.6rem 1rem">{tabs}</div>' + body
            self._send(PAGE.format(title=f"Camera {esc(app.label(self.cam))}", body=body, msg=m, selector=sel))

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
                    self._send("Not found", "text/plain", 404)
            except Exception as e:  # show the error instead of dropping the connection
                self._page(f'<div class="card bad">Error: {esc(str(e))}</div>')

        def status(self, q):
            with app.lock, app.client(self.cam) as c:
                ver = c.result("magicBox.getSoftwareVersion")["version"]
                rows = {
                    "Modelo": c.result("magicBox.getDeviceType")["type"],
                    "Serial number": c.result("magicBox.getSerialNo")["sn"],
                    "Firmware": f'{ver["Version"]} ({ver["BuildDate"]})',
                    "Camera time": c.result("global.getCurrentTime")["time"],
                    "WiFi (SSID)": c.get_config("WLan")["wlan0"]["SSID"] or "—",
                    "WiFi signal": f'{c.result("netApp.getDevApInfo").get("rssi")} dBm',
                    "Imou cloud": "enabled" if c.get_config("VSP_PaaS")["Enable"] else "disabled",
                    "P2P": "enabled" if c.get_config("T2UServer")["Enable"] else "disabled",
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
            body = ('<div class="grid"><div class="card"><h3>Device</h3><table>'
                    + "".join(f"<tr><th>{esc(k)}</th><td>{esc(str(v))}</td></tr>" for k, v in rows.items())
                    + '</table><form method="post" action="/action"><p><button name="do" value="timesync">'
                      'Sync time with this device</button> <button name="do" value="reboot" '
                      'onclick="return confirm(\'Reboot the camera?\')">Reboot</button></p></form></div>'
                    + '<div class="card"><h3>View</h3><a href="/live"><img class="live" src="/snapshot.jpg"></a></div></div>'
                    + f'<div class="card"><h3>Network</h3><table><tr><th>Interface</th><th>MAC</th><th>IP</th><th>Status</th></tr>{ifrows}</table></div>'
                    + f'<div class="card"><h3>Storage</h3><table>{storows or "<tr><td>No SD card</td></tr>"}</table></div>')
            self._page(body, q.get("msg", ""))

        def live(self, q):
            url = rtsp.live_url(self.cam)
            body = ('<div class="card"><h3>Live (photo every 2 s, 640×480)</h3>'
                    '<img class="live" id="v" src="/snapshot.jpg">'
                    f'<p>Full video (main stream, H.265) in VLC or another player: <code>{esc(url)}</code> '
                    '(user admin + your password).</p></div>'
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
                        field = (f'<select name="f{i}"><option value="1"{" selected" if v else ""}>Yes</option>'
                                 f'<option value="0"{"" if v else " selected"}>No</option></select>')
                    else:
                        field = f'<input name="f{i}" value="{esc(str(v))}">'
                    rows += f"<tr><td>{esc(label)}</td><td>{field}</td><td><code>{esc(sec)}.{esc(path)}</code></td></tr>"
            body = (f'<div class="card"><h3>Quick settings</h3><form method="post" action="/settings">'
                    f'<table>{rows}</table><p><button>Save changes</button> '
                    '(a backup copy is saved in local/backups before each change)</p></form></div>')
            self._page(body, q.get("msg", ""))

        def recordings(self, q):
            day = q.get("day")
            rows = ""
            with app.lock, app.client(self.cam) as c:
                if not day:  # today according to the camera (recordings use its local time)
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
            body = (f'<div class="card"><h3>Recordings for {esc(day)}</h3>'
                    f'<p><a href="?day={prev}">◀ {prev}</a> · <a href="?day={nxt}">{nxt} ▶</a> · '
                    f'<form style="display:inline"><input type="date" name="day" value="{esc(day)}"><button>Go</button></form></p>'
                    '<p>Open them in VLC with the URL (user admin + password), or save them with '
                    '<code>imou record salida.mp4 --path RUTA</code>.</p>'
                    f'<table><tr><th>Start</th><th>Duration</th><th>Size</th><th>Event</th><th>RTSP</th></tr>'
                    f'{rows or "<tr><td colspan=5>No recordings that day</td></tr>"}</table></div>')
            self._page(body)

        def zones(self, q):
            """Motion detection zones: 22×18 grid over the image. Each Region row is a
            22-bit mask; bit 0 = left column (Dahua convention)."""
            w = int(q.get("w", 0))
            with app.lock, app.client(self.cam) as c:
                md = c.get_config("MotionDetect")[0]
            wins = md["MotionDetectWindow"]
            win = wins[w]
            rows = win["Region"]
            cells = "".join(f'<div class="z{" on" if rows[r] >> col & 1 else ""}"></div>'
                            for r in range(18) for col in range(22))
            tabs = " ".join(
                (f"<b>{esc(x.get('Name', f'Zone {i+1}'))}</b>" if i == w else
                 f'<a href="/zones?w={i}">{esc(x.get("Name", f"Zone {i+1}"))}</a>')
                + (" ●" if any(x["Region"]) else "") for i, x in enumerate(wins))
            body = f"""<div class="card"><h3>Motion detection zones</h3>
<p>{tabs} &nbsp;·&nbsp; Detection: <b class="{'ok' if md.get('Enable') else 'bad'}">
{'enabled' if md.get('Enable') else 'disabled'}</b>. Click or drag over the image to mark the cells this zone watches (red = watched). ● = zone with cells.</p>
<div style="position:relative;display:inline-block;max-width:100%">
<img class="live" src="/snapshot.jpg" style="display:block;width:100%;min-width:320px">
<div id="g" style="position:absolute;inset:0;display:grid;grid-template-columns:repeat(22,1fr);
grid-template-rows:repeat(18,1fr);user-select:none;touch-action:none">{cells}</div></div>
<form method="post" action="/zones?w={w}" onsubmit="pack()">
<p><button type="button" onclick="all_(1)">All</button> <button type="button" onclick="all_(0)">None</button>
<button type="button" onclick="inv()">Invert</button></p>
<p>Sensitivity (0-100, higher = detects smaller changes)
<input name="Sensitive" type="number" min="0" max="100" value="{int(win.get('Sensitive', 60))}">
&nbsp; Threshold (% of area that must change, 0-100)
<input name="Threshold" type="number" min="0" max="100" value="{int(win.get('Threshold', 8))}"></p>
<input type="hidden" name="rows" id="rows"><p><button>Save zone</button>
(a copy of MotionDetect is saved in local/backups)</p></form></div>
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
                    except Exception:  # noqa: BLE001 — many cameras have no presets
                        presets = []
            except Exception as e:  # noqa: BLE001
                self._page(f'<div class="card"><h3>PTZ</h3><p class="bad">No PTZ: {esc(str(e))}</p></div>')
                return
            fixed = info.get("via") == "onvif" and not info.get("presets_max") and not info.get("zoom")
            warn = ('<p class="bad">Looks like a <b>fixed</b> camera: it exposes a generic ONVIF PTZ with no motor. '
                    'The buttons will do nothing.</p>' if fixed else "")
            b = lambda d, label: (f'<button name="dir" value="{d}" style="width:3.2rem;height:3.2rem;'  # noqa: E731
                                  f'font-size:1.3rem">{label}</button>')
            pad = (f'<form method="post" action="/ptz"><input type="hidden" name="do" value="move">'
                   f'<div style="display:grid;grid-template-columns:repeat(3,3.4rem);gap:.3rem">'
                   f'{b("upleft","↖")}{b("up","↑")}{b("upright","↗")}{b("left","←")}'
                   f'<span></span>{b("right","→")}{b("downleft","↙")}{b("down","↓")}{b("downright","↘")}</div>'
                   f'<p><button name="dir" value="zoomin">Zoom +</button> '
                   f'<button name="dir" value="zoomout">Zoom −</button></p>'
                   f'<p>Speed <input name="speed" type="number" step="0.1" min="0.1" max="1" value="0.5"> '
                   f'Duration (s) <input name="seconds" type="number" step="0.1" min="0.1" max="5" value="0.5"></p>'
                   f'</form>')
            plist = "".join(
                f'<form method="post" action="/ptz" style="display:inline"><input type="hidden" name="do" '
                f'value="goto"><button name="preset" value="{esc(str(x["id"]))}">{esc(x["name"] or str(x["id"]))}'
                f'</button></form> ' for x in presets) or "<i>none</i>"
            save = ('<form method="post" action="/ptz"><input type="hidden" name="do" value="save">'
                    'Save current position as preset no. <input name="preset" type="number" min="1" max="255" '
                    'value="1" style="width:5rem"> name <input name="name"> <button>Save</button></form>')
            body = (f'<div class="grid"><div class="card"><h3>PTZ (via {esc(info.get("via", "?"))})</h3>{warn}{pad}'
                    f'<h4>Saved positions</h4><p>{plist}</p>{save}</div>'
                    f'<div class="card"><img class="live" id="v" src="/snapshot.jpg"></div></div>'
                    '<script>setInterval(()=>{document.getElementById("v").src="/snapshot.jpg?"+Date.now()},1500)</script>')
            self._page(body, q.get("msg", ""))

        # ---------------------------------------------------------------- All
        def all_cams(self, q):
            from .cli import health_check
            cards = ""
            for h in list(app.hosts):
                with app.lock:
                    r = health_check(h, app.user, app.password)
                ok = not r["problems"]
                estado = ('<b class="ok">OK</b>' if ok else
                          '<b class="bad">' + "<br>".join(esc(p) for p in r["problems"]) + "</b>")
                datos = "<br>".join(f"{esc(k)}: {esc(str(v))}" for k, v in r["data"].items())
                back = urllib.parse.quote("/live")
                cards += (f'<div class="card"><h3 style="margin-top:0">{esc(r["name"])} '
                          f'<small style="color:#888">{esc(h)}</small></h3>'
                          f'<a href="/select?cam={esc(h)}&back={back}"><img class="live" '
                          f'src="/snapshot.jpg?cam={esc(h)}&t={time.time():.0f}"></a>'
                          f'<p>{estado}</p><p style="font-size:.85rem;color:#555">{datos}</p>'
                          f'<p><a href="/select?cam={esc(h)}&back=/">Open</a></p></div>')
            body = ('<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:1rem">'
                    f'{cards}</div><p style="color:#666">Same checks as <code>imou health</code>: time, NTP, '
                    'daylight saving, microSD, cloud/P2P and detection.</p>')
            self._page(body, q.get("msg", ""))

        # ------------------------------------------------------- Image and video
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
<div class="card"><h3>Image</h3><table>
<tr><td>Brightness</td><td>{rng("c_Brightness", col["Brightness"])}</td></tr>
<tr><td>Contrast</td><td>{rng("c_Contrast", col["Contrast"])}</td></tr>
<tr><td>Saturation</td><td>{rng("c_Saturation", col["Saturation"])}</td></tr>
<tr><td>Sharpness</td><td>{rng("s_Sharpness", sh["Sharpness"])}</td></tr>
<tr><td>Day / night</td><td>{sel("dn_Mode", dn["Mode"], DAYNIGHT)}</td></tr>
<tr><td>Day/night sensitivity</td><td>{sel("dn_Sensitivity", dn["Sensitivity"], [(1, "1 low"), (2, "2 medium"), (3, "3 high")])}</td></tr>
<tr><td>Switch delay (s)</td><td>{sel("dn_Delay", dn["Delay"], [(d, str(d)) for d in range(2, 11)])}</td></tr>
<tr><td>Backlight</td><td>{sel("bl_Mode", bl["Mode"], BACKLIGHT)}</td></tr>
<tr><td>Mirror / flip</td><td>{chk("ic_Mirror", ic["Mirror"])} mirror &nbsp; {chk("ic_Flip", ic["Flip"])} flip</td></tr>
</table><p style="color:#666;font-size:.85rem">Active image profile: {p} (VideoInMode). Factory values are 50.</p></div>
<div class="card"><h3>Video</h3><table>
<tr><th colspan="2">Main stream (recording, RTSP subtype=0)</th></tr>
<tr><td>Resolution</td><td>{sel("m_res", cur_main, res_opts(st["pd_main"]))}</td></tr>
<tr><td>Frames/s</td><td>{sel("m_fps", mv["FPS"], fps)}</td></tr>
<tr><td>Bitrate</td><td>{sel("m_br", mv["BitRate"], brs_main)}</td></tr>
<tr><td>Control</td><td>{sel("m_brc", mv["BitRateControl"], [("CBR", "CBR (constant)"), ("VBR", "VBR (variable)")])}</td></tr>
<tr><td>Codec</td><td>{sel("m_codec", mv["Compression"], [("H.265", "H.265 (less space)"), ("H.264", "H.264 (more compatible)")])}</td></tr>
<tr><th colspan="2">Sub stream (quick view, subtype=1)</th></tr>
<tr><td>Resolution</td><td>{sel("e_res", cur_extra, res_opts(st["pd_extra"]))}</td></tr>
<tr><td>Frames/s</td><td>{sel("e_fps", ev["FPS"], fps)}</td></tr>
<tr><td>Bitrate</td><td>{sel("e_br", ev["BitRate"], brs_extra)}</td></tr>
</table><p style="color:#666;font-size:.85rem">Higher resolution and bitrate = better image but the microSD holds
fewer hours. Changing the video restarts the stream for a few seconds.</p></div></div>
<p><button>Save</button> (a copy of each section is saved in local/backups; it is re-read and a notice is shown if the camera adjusts anything)</p></form>"""
            self._page(body, q.get("msg", ""))

        # -------------------------------------------------------------- Masks
        def masks(self, q):
            with app.lock, app.client(self.cam) as c:
                covers = c.get_config("VideoWidget")[0]["Covers"]
            data = [{"en": bool(cv.get("EncodeBlend")), "r": cv.get("Rect", [0, 0, 0, 0])} for cv in covers]
            radios = " ".join(f'<label><input type="radio" name="sel" value="{i}"{" checked" if i == 0 else ""}> '
                              f'Mask {i + 1}</label> <label><input type="checkbox" id="en{i}"> active</label> '
                              f'&nbsp;&nbsp;' for i in range(len(covers)))
            body = ('<div class="card"><h3>Privacy masks</h3>'
                    '<p>Choose a mask and <b>drag over the image</b> to draw the rectangle to be hidden '
                    'in the video and recordings. Uncheck "active" to remove it.</p>'
                    f'<p>{radios}</p>'
                    '<div id="box" style="position:relative;display:inline-block;max-width:100%;cursor:crosshair;'
                    'user-select:none;touch-action:none"><img class="live" src="/snapshot.jpg" '
                    'style="display:block;width:100%;min-width:320px" draggable="false"></div>'
                    '<form method="post" action="/masks" onsubmit="pack()"><input type="hidden" name="covers" '
                    'id="covers"><p><button>Save masks</button> (a copy of VideoWidget is saved in local/backups)</p></form>'
                    '<p style="color:#666;font-size:.85rem">The preview is the ONVIF snapshot: on some models '
                    '(IPC-F42) that snapshot does not include the text or masks even though they appear in the video.</p></div>'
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
                        raise ValueError(f"Not enabling the list: it does not include this machine's IP ({me}) and "
                                         "you would lose access. Add it to the list.")
                changed = [s for s in new if new[s] != tables[s]]
                for s in changed:
                    app.backup(s, tables[s])
                    c.set_config(s, new[s])
                adjusted = [s for s in changed if c.get_config(s) != new[s]]
            if not changed:
                return "No changes"
            msg = "Saved: " + ", ".join(changed)
            if adjusted:
                msg += ". NOTE: the camera adjusted values in " + ", ".join(adjusted) + " (check the page)"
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
                          '<p><button onclick="return confirm(\'Save to the camera?\')">Save to the camera</button> '
                          '(a backup copy is saved in local/backups first)</p></form>')
            body = (f'<div class="card"><h3>Configuration editor (advanced)</h3><form>'
                    f'<select name="name">{opts}</select> <button>Open</button></form>{editor}'
                    '<p>Warning: WiFi keys and other secrets are shown here in plain text.</p></div>')
            self._page(body, q.get("msg", ""))

        # -- POST
        def _save_image(self, f) -> str:
            def num(k, lo, hi):
                v = int(f[k])
                if not lo <= v <= hi:
                    raise ValueError(f"{k} out of range {lo}-{hi}")
                return v

            def choice(k, options):
                if f[k] not in options:
                    raise ValueError(f"invalid value for {k}: {f[k]}")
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
                    raise ValueError(f"main resolution not supported: {m_res}")
                e_res = f["e_res"]
                if e_res not in st["pd_extra"] and e_res != res_name(ev0["Width"], ev0["Height"], st["pd_extra"]):
                    raise ValueError(f"sub resolution not supported: {e_res}")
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
                return "No changes"
            msg = "Saved: " + ", ".join(changed)
            if adjusted:
                msg += ". NOTE: the camera adjusted values in " + ", ".join(adjusted) + " (check the page)"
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
                    msg = ("Saved: " + ", ".join(l for _, l in changed)) if changed else "No changes"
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
                            raise ValueError("wrong number of masks")
                        for cv, m in zip(covers, covers_in):
                            r = [int(x) for x in m["r"]]
                            if len(r) != 4 or not all(0 <= x <= 8191 for x in r):
                                raise ValueError("rectangle out of 0-8191")
                            en = bool(m["en"]) and r[2] > r[0] and r[3] > r[1]
                            cv["Rect"], cv["EncodeBlend"], cv["PreviewBlend"] = r, en, en
                        old = c.get_config("VideoWidget")
                        if old != vw:
                            app.backup("VideoWidget", old)
                            c.set_config("VideoWidget", vw)
                            msg = "Masks saved: " + (", ".join(
                                str(i + 1) for i, cv in enumerate(covers) if cv["EncodeBlend"]) or "none active")
                        else:
                            msg = "No changes"
                    self._redirect("/masks?msg=" + urllib.parse.quote(msg))
                elif u.path == "/ptz":
                    from . import ptz as ptzmod
                    with app.lock, ptzmod.PTZ(self.cam, app.user, app.password) as p:
                        do = f.get("do")
                        if do == "move":
                            sp = min(1.0, max(0.1, float(f.get("speed", 0.5))))
                            sec = min(5.0, max(0.1, float(f.get("seconds", 0.5))))
                            p.move(f["dir"], sp, sec)
                            msg = f"Moved {f['dir']}"
                        elif do == "goto":
                            p.goto(f["preset"]); msg = f"Going to {f['preset']}"
                        elif do == "save":
                            p.save(int(f["preset"]), f.get("name", "")); msg = f"Saved preset {f['preset']}"
                        else:
                            msg = "Unknown action"
                    self._redirect("/ptz?msg=" + urllib.parse.quote(msg))
                elif u.path == "/zones":
                    w = int(q.get("w", 0))
                    rows = json.loads(f["rows"])
                    if (not isinstance(rows, list) or len(rows) != 18
                            or not all(isinstance(v, int) and 0 <= v < 1 << 22 for v in rows)):
                        raise ValueError("invalid grid")
                    sens, thr = int(f["Sensitive"]), int(f["Threshold"])
                    if not (0 <= sens <= 100 and 0 <= thr <= 100):
                        raise ValueError("sensitivity/threshold out of 0-100")
                    with app.lock, app.client(self.cam) as c:
                        md = c.get_config("MotionDetect")
                        app.backup("MotionDetect", json.loads(json.dumps(md)))
                        win = md[0]["MotionDetectWindow"][w]
                        win["Region"], win["Sensitive"], win["Threshold"] = rows, sens, thr
                        c.set_config("MotionDetect", md)
                    self._redirect(f"/zones?w={w}&msg=" + urllib.parse.quote("Zone saved"))
                elif u.path == "/config":
                    name = q["name"]
                    new = json.loads(f["json"])
                    with app.lock, app.client(self.cam) as c:
                        app.backup(name, c.get_config(name))
                        c.set_config(name, new)
                    self._redirect(f"/config?name={urllib.parse.quote(name)}&msg=Saved")
                elif u.path == "/action":
                    with app.lock, app.client(self.cam) as c:
                        if f.get("do") == "timesync":
                            tz = c.get_config("NTP")["TimeZone"]
                            t = dvrip.camera_local_now(tz, dvrip.dst_active(c.get_config("Locales"), tz))
                            r = c.call("global.setCurrentTime", {"time": t, "tolerance": 5})
                            msg = f"Time sent: {t} ({'OK' if r.get('result') else r.get('error')})"
                        elif f.get("do") == "reboot":
                            c.call("magicBox.reboot")
                            msg = "Rebooting the camera (takes ~1 min)"
                        else:
                            msg = "Unknown action"
                    self._redirect("/?msg=" + urllib.parse.quote(msg))
                else:
                    self._send("Not found", "text/plain", 404)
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
    print(f"Web UI at http://{bind}:{port}/  (camera {host})" + ("  [requires user/password]" if require_auth else ""))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
