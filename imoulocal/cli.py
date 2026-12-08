"""imou — control local de cámaras Imou/Dahua sin nube ni apps.

Credenciales: --user (admin por defecto) y la contraseña en la variable IMOU_PASS
o se pide por teclado. La cámara se indica con --host IP, --serial SERIE o --mac MAC (se busca sola).
"""
from __future__ import annotations

import argparse
import getpass
import json
import socket
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import dhip, dvrip, onvif, rtsp

# Métodos que pueden dejar la cámara inservible o borrar datos. `imou call` se niega
# a ejecutarlos salvo con --i-know-what-im-doing.
DANGEROUS = {
    "magicBox.resetSystem", "magicBox.setBootParams", "magicBox.setOtpInfo", "magicBox.setAntiFallBackInfo",
    "magicBox.setTracingCode", "magicBox.shutdown", "upgrader.prepare", "upgrader.appendData",
    "upgrader.execute", "CloudUpgrader.execute", "devStorage.formatPatition", "log.clear",
    "configManager.restore", "configManager.restoreExcept", "configManager.deleteConfig",
    "configManager.importPackConfig", "userManager.deleteUser", "userManager.deleteGroup",
}

CONFIG_NAMES = """Network WLan AccessPoint NTP Locales General Encode EncodeEncrypt VideoInOptions VideoInMode
VideoColor VideoInDayNight VideoInSharpness VideoInDenoise VideoImageControl VideoWidget ChannelTitle VideoStandard
MotionDetect SmartMotionDetect AudioDetect LoginFailureAlarm NetAbort IPConflict StorageNotExist StorageFailure
StorageLowSpace RecordMode Record RecordStoragePoint Snap MediaGlobal StorageGroup Multicast RTSP DVRIP Web Email
AccessFilter Lighting LightingScheme AudioInput AudioInputVolume AudioOutputVolume T2UServer VSP_PaaS AutoMaintain
SmartEncode NAS Telnet DeviceDiscovery VSP_GAYS VSP_CGI""".split()


# --------------------------------------------------------------------------- utilidades
def out(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def password(args) -> str:
    return os.environ.get("IMOU_PASS") or getpass.getpass(f"Contraseña de {args.user}: ")


def resolve_host(args) -> str:
    if args.host:
        return args.host
    if args.mac or args.serial:
        for d in dhip.discover():
            if (args.mac and d.mac == args.mac.lower()) or (args.serial and d.serial == args.serial):
                return d.ip
        sys.exit(f"No encuentro la cámara {args.mac or args.serial} (con cable+WiFi a la vez a veces solo"
                 " responde una interfaz: prueba --serial)")
    sys.exit("Indica --host IP, --serial SERIE o --mac MAC")


def client(args) -> dvrip.Client:
    return dvrip.Client(resolve_host(args), args.user, password(args))


def set_path(obj, path: str, value):
    """Asigna value en obj siguiendo una ruta tipo 'wlan0.Network.DhcpEnable' o 'RTP.0.Port'."""
    parts = path.split(".")
    cur = obj
    for p in parts[:-1]:
        cur = cur[int(p)] if isinstance(cur, list) else cur[p]
    last = parts[-1]
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        if last not in cur:
            raise KeyError(f"'{last}' no existe en la configuración (¿mayúsculas?)")
        cur[last] = value


def parse_value(s: str):
    try:
        return json.loads(s)
    except ValueError:
        return s


def backup_dir() -> Path:
    p = Path(os.environ.get("IMOU_BACKUP_DIR", "local/backups"))
    p.mkdir(parents=True, exist_ok=True)
    return p


# --------------------------------------------------------------------------- comandos
def cmd_discover(args):
    devs = dhip.discover(args.timeout)
    if args.json:
        out([{"ip": d.ip, "mac": d.mac, **d.info} for d in devs])
        return
    print(f"{'IP':16} {'MAC':18} {'MODELO':12} {'SERIE':16} {'MÁSCARA':16} ESTADO")
    for d in devs:
        st = {True: "inicializada", False: "SIN INICIALIZAR", None: "?"}[d.initialized]
        print(f"{d.ip:16} {d.mac:18} {d.model:12} {d.serial:16} {d.netmask:16} {st} ({d.init_raw})")


def cmd_init(args):
    d = dhip.find(args.mac)
    if not d:
        sys.exit("No encuentro la cámara por esa MAC")
    print(f"Cámara {d.ip} {d.model} {d.serial}: Init={d.init_raw}")
    if d.initialized is not False:
        sys.exit("No figura como sin inicializar. Nada que hacer.")
    while True:
        p1 = getpass.getpass("Nueva contraseña admin: ")
        if (e := dhip.validate_password(p1)):
            print(e); continue
        if p1 == getpass.getpass("Repite: "):
            break
        print("No coinciden.")
    mail = args.mail if args.mail is not None else input("Correo de recuperación (Enter = vacío): ").strip()
    ok, resp = dhip.initialize(args.mac, p1, mail)
    for r in resp:
        print("respuesta:", json.dumps(r, ensure_ascii=False))
    print("✅ Inicializada" if ok else "❌ No se inicializó")


def cmd_info(args):
    with client(args) as c:
        def get(method, key):  # cada modelo/firmware tiene un subconjunto distinto: lo que falte, se omite
            r = c.call(method)
            return ((r.get("params") or {}).get(key)) if r.get("result") else None
        info = {k: v for k, v in {
            "tipo": get("magicBox.getDeviceType", "type"),
            "serie": get("magicBox.getSerialNo", "sn"),
            "firmware": get("magicBox.getSoftwareVersion", "version"),
            "hardware": get("magicBox.getHardwareVersion", "version"),
            "sistema": get("magicBox.getSystemInfoNew", "info"),
            "vendor": get("magicBox.getVendor", "Vendor"),
            "hora": get("global.getCurrentTime", "time"),
            "interfaces": get("netApp.getNetInterfaces", "netInterface"),
            "almacenamiento": get("storage.getDeviceAllInfo", "info") or "sin microSD",
            "usuarios_conectados": get("userManager.getActiveUserInfoAll", "users"),
        }.items() if v is not None}
        out(info)


def cmd_config(args):
    with client(args) as c:
        if args.action == "list":
            ok = []
            for n in CONFIG_NAMES:
                if c.call("configManager.getConfig", {"name": n}).get("result"):
                    ok.append(n)
            print("\n".join(ok))
        elif args.action == "get":
            t = c.get_config(args.name)
            out(t if args.show_secrets else dvrip.redact(t))
        elif args.action == "default":
            out(dvrip.redact(c.get_default(args.name)))
        elif args.action == "set":
            t = c.get_config(args.name)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            bf = backup_dir() / f"{args.name}-{stamp}.json"
            bf.write_text(json.dumps(t, indent=1, ensure_ascii=False))
            if args.file:
                new = json.loads(Path(args.file).read_text())
            else:
                new = json.loads(json.dumps(t))
                for kv in args.assign:
                    k, _, v = kv.partition("=")
                    set_path(new, k, parse_value(v))
            c.set_config(args.name, new)
            print(f"OK. Copia anterior en {bf}")
            out(dvrip.redact(c.get_config(args.name)))
        elif args.action == "backup":
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            d = backup_dir() / f"full-{stamp}"
            d.mkdir(parents=True)
            n = 0
            for name in CONFIG_NAMES:
                j = c.call("configManager.getConfig", {"name": name})
                if j.get("result"):
                    (d / f"{name}.json").write_text(json.dumps(j["params"]["table"], indent=1, ensure_ascii=False))
                    n += 1
            print(f"{n} secciones guardadas en {d}  (incluye claves WiFi: no lo compartas)")


def cmd_wifi(args):
    with client(args) as c:
        if args.action == "scan":
            nets = c.result("netApp.scanWLanDevices", {"Name": "wlan0", "SSID": ""}, timeout=40)["wlanDevice"]
            for w in sorted(nets, key=lambda w: -w["Strength"]):
                ssid = w["SSID"]
                try:
                    ssid = ssid.encode("latin-1").decode("utf-8")
                except UnicodeError:
                    pass
                print(f"{w['Strength']:4}%  {w['BSSID']}  auth={w['AuthMode']} encr={w['EncrAlgr']}  {ssid}")
        elif args.action == "status":
            w = c.get_config("WLan")["wlan0"]
            ifs = c.result("netApp.getNetInterfaces")["netInterface"]
            rssi = c.result("netApp.getDevApInfo").get("rssi")
            out({"SSID": w["SSID"], "Enable": w["Enable"], "Encryption": w["Encryption"],
                 "Network": w["Network"], "rssi_dBm": rssi,
                 "interfaces": [{k: i[k] for k in ("Name", "ConnStatus", "PhysicalAddress")} for i in ifs]})
        elif args.action == "set":
            key = os.environ.get("IMOU_WIFI_PASS") or getpass.getpass(f"Clave WiFi de {args.ssid}: ")
            table = c.get_config("WLan")
            w = table["wlan0"]
            w.update({"Enable": True, "ConnectEnable": True, "LinkEnable": True, "SSID": args.ssid,
                      "KeyFlag": True, "KeyType": "ASCII", "Encryption": args.encryption, "KeyID": 0,
                      "Keys": [key, "", "", ""]})
            c.set_config("WLan", table)
            print("Configuración enviada. La cámara tarda ~30 s en conectar; usa 'imou discover'.")


def cmd_time(args):
    with client(args) as c:
        if args.action == "get":
            ntp = c.get_config("NTP")
            out({"hora": c.result("global.getCurrentTime")["time"], "TimeZone": ntp["TimeZone"],
                 "NTP": {k: ntp[k] for k in ("Enable", "Address", "Port", "UpdatePeriod")},
                 "DST": c.get_config("Locales")["DSTEnable"]})
        elif args.action == "sync":
            # global.setCurrentTime espera la hora LOCAL de la cámara (verificado). Se calcula desde el
            # reloj UTC de este equipo + la zona configurada en la cámara.
            ntp = c.get_config("NTP")
            dst = args.dst or dvrip.dst_active(c.get_config("Locales"), ntp["TimeZone"])
            t = dvrip.camera_local_now(ntp["TimeZone"], dst)
            r = c.call("global.setCurrentTime", {"time": t, "tolerance": 5})
            print("setCurrentTime", t, "->", r.get("result"))
            print("hora cámara:", c.result("global.getCurrentTime")["time"])


def camera_window(c, since: str | None, to: str | None, hours: int = 24) -> tuple[str, str]:
    """Intervalo por defecto en hora de la CÁMARA (las grabaciones usan su hora local, no la de este equipo)."""
    if since and to:
        return since, to
    ntp = c.get_config("NTP")
    now = datetime.strptime(dvrip.camera_local_now(
        ntp["TimeZone"], dvrip.dst_active(c.get_config("Locales"), ntp["TimeZone"])), "%Y-%m-%d %H:%M:%S")
    return (since or (now - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S"),
            to or (now + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S"))


def find_recordings(c, start: str, end: str, ftype: str = "dav", event: str | None = None, limit: int = 1000):
    """Genera los archivos de la microSD entre start y end (hora de la cámara), vía mediaFileFind."""
    obj = c.instance("mediaFileFind.factory.create")
    try:
        cond = {"Channel": 0, "StartTime": start, "EndTime": end, "Types": [ftype]}
        if event:
            cond["Events"] = [event]
        if not c.call("mediaFileFind.findFile", {"condition": cond}, obj, timeout=60).get("result"):
            return
        total = 0
        while total < limit:
            r = c.call("mediaFileFind.findNextFile", {"count": min(100, limit - total)}, obj, timeout=60)
            infos = (r.get("params") or {}).get("infos") or []
            if not infos:
                break
            yield from infos
            total += len(infos)
    finally:
        c.call("mediaFileFind.close", None, obj)
        c.call("mediaFileFind.destroy", None, obj)


def cmd_recordings(args):
    n = 0
    with client(args) as c:
        start, end = camera_window(c, args.since, args.to)
        for f in find_recordings(c, start, end, args.type, args.event, args.limit):
            n += 1
            if args.json:
                print(json.dumps(f, ensure_ascii=False))
            else:
                ev = ",".join(f.get("Events") or [])
                print(f"{f['StartTime']}  {f['Duration']:5}s  {f['Length']/1e6:7.1f} MB  {ev:12} {f['FilePath']}")
    if not n:
        print("Sin resultados")


def cmd_url(args):
    host = resolve_host(args)
    pwd = password(args) if args.with_password or args.check else None
    if args.kind == "live":
        url = rtsp.live_url(host, subtype=args.subtype)
    elif args.kind == "playback":
        url = rtsp.playback_url(host, args.start, args.end)
    else:
        url = rtsp.file_url(host, args.path)
    print(url.replace("rtsp://", f"rtsp://{args.user}:{pwd}@") if args.with_password else url)
    if args.check:
        code, _ = rtsp.describe(url, args.user, pwd)
        print("RTSP DESCRIBE ->", code, "OK" if code == 200 else "")


def cmd_snapshot(args):
    host = resolve_host(args)
    pwd = password(args)
    if not args.full:
        # ONVIF snapshot por HTTP: sin dependencias, resolución fija 640x480 en este firmware.
        print("Guardado en", onvif.snapshot(host, args.user, pwd, args.output))
        return
    url = rtsp.live_url(host, args.user, pwd, subtype=0)
    try:
        print("Guardado en", rtsp.snapshot(url, args.output))
    except RuntimeError as e:
        if shutil.which("ffmpeg"):
            subprocess.run(["ffmpeg", "-loglevel", "error", "-rtsp_transport", "tcp", "-y", "-i", url,
                            "-frames:v", "1", args.output], check=True)
            print("Guardado en", args.output)
        else:
            sys.exit(f"{e}  (o instala ffmpeg; sin --full la foto sale a 640x480 sin dependencias)")


def cmd_onvif(args):
    host = resolve_host(args)
    pwd = password(args)
    ops = {"info": ("device_service", "device", "GetDeviceInformation", ""),
           "services": ("device_service", "device", "GetServices", "<IncludeCapability>false</IncludeCapability>"),
           "profiles": ("media_service", "media", "GetProfiles", ""),
           "network": ("device_service", "device", "GetNetworkInterfaces", ""),
           "time": ("device_service", "device", "GetSystemDateAndTime", ""),
           "users": ("device_service", "device", "GetUsers", ""),
           "scopes": ("device_service", "device", "GetScopes", "")}
    if args.action == "raw":
        xml = onvif.soap(host, args.service, args.body, args.user, pwd)
    else:
        svc, ns, operation, inner = ops[args.action]
        xml = onvif.op(host, svc, ns, operation, user=args.user, password=pwd, inner=inner)
    out(onvif.strip_xml(xml) if not args.xml else xml)


def cmd_record(args):
    """Guarda vídeo (directo, intervalo o archivo SD). Por defecto en .ts con el grabador propio
    (Python puro); para otros formatos (.mp4, .mkv) usa ffmpeg si está instalado."""
    host = resolve_host(args)
    pwd = password(args)
    if args.path:
        url = rtsp.file_url(host, args.path)
    elif args.start:
        url = rtsp.playback_url(host, args.start, args.end)
    else:
        url = rtsp.live_url(host, subtype=args.subtype)
    if args.output.lower().endswith(".ts") or not shutil.which("ffmpeg"):
        if not args.output.lower().endswith(".ts"):
            print("Sin ffmpeg solo se puede grabar en .ts; cambia la extensión o instala ffmpeg.", file=sys.stderr)
            sys.exit(2)
        from . import rtsprec
        if not args.seconds and not (args.path or args.start):
            print("Grabando en directo hasta Ctrl+C…")
        try:
            with rtsprec.Session(url, args.user, pwd, timeout=10) as s:
                st = s.record(args.output, seconds=args.seconds, audio=not args.no_audio)
        except KeyboardInterrupt:
            st = None
        print(f"Guardado en {args.output}" + (f" ({st['codec']}, {st['video_frames']} fotogramas, "
                                              f"{st['bytes'] / 1e6:.1f} MB)" if st else ""))
        return
    auth_url = url.replace("rtsp://", f"rtsp://{args.user}:{pwd}@", 1)
    cmd = ["ffmpeg", "-loglevel", "error", "-rtsp_transport", "tcp", "-y", "-i", auth_url, "-c", "copy"]
    if args.seconds:
        cmd += ["-t", str(args.seconds)]
    subprocess.run(cmd + [args.output], check=True)
    print("Guardado en", args.output)


def cmd_download(args):
    """Copia las grabaciones de la microSD a DIR/<cámara>/<día>/, saltándose las ya descargadas.
    Llegan a velocidad real (la cámara no acelera la reproducción)."""
    from . import rtsprec
    pwd = password(args)
    grand = 0
    for host in all_hosts(args):
        with dvrip.Client(host, args.user, pwd) as c:
            name = _safe(c.get_config("ChannelTitle")[0].get("Name") or c.result("magicBox.getSerialNo")["sn"])
            start, end = camera_window(c, args.since, args.to)
            files = list(find_recordings(c, start, end, "dav", args.event, args.limit))
        todo = []
        for f in files:
            day, hms = f["StartTime"].split()
            ev = "_".join(f.get("Events") or []) or "rec"
            dest = Path(args.dir) / name / day / f"{hms.replace(':', '.')}_{f['Duration']}s_{ev}.ts"
            if not dest.exists():
                todo.append((f, dest))
        secs = sum(f["Duration"] for f, _ in todo)
        print(f"{name} ({host}): {len(files)} grabaciones, {len(todo)} nuevas (~{secs // 60} min de descarga)")
        for i, (f, dest) in enumerate(todo, 1):
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_suffix(".part")
            try:
                with rtsprec.Session(rtsp.file_url(host, f["FilePath"]), args.user, pwd, timeout=8) as s:
                    st = s.record(str(part), seconds=f["Duration"] + 30)
                part.rename(dest)
                grand += 1
                print(f"  [{i}/{len(todo)}] {dest.relative_to(args.dir)}  {st['bytes'] / 1e6:.1f} MB")
            except Exception as e:  # noqa: BLE001 — se reintenta en la próxima ejecución
                part.unlink(missing_ok=True)
                print(f"  [{i}/{len(todo)}] ERROR {f['FilePath']}: {e}", file=sys.stderr)
            time.sleep(1)
    print(f"Descargadas {grand} grabaciones nuevas en {args.dir}/")


def cmd_events(args):
    with client(args) as c:
        obj = c.instance("eventManager.factory.instance")
        codes = args.codes.split(",")
        print("attach:", c.result("eventManager.attach", {"codes": codes}, obj), "— Ctrl+C para salir")
        last_ka = time.time()
        try:
            while True:
                ev = c.recv_notification(5)
                if ev:
                    print(datetime.now().strftime("%H:%M:%S"), json.dumps(ev.get("params", ev), ensure_ascii=False))
                if time.time() - last_ka > 30:
                    c.keepalive(); last_ka = time.time()
        except KeyboardInterrupt:
            pass
        finally:
            c.call("eventManager.detach", {"codes": codes}, obj)


def cmd_cloud(args):
    with client(args) as c:
        paas, t2u = c.get_config("VSP_PaaS"), c.get_config("T2UServer")
        if args.action == "status":
            out({"VSP_PaaS (nube Imou)": {k: paas.get(k) for k in ("Enable", "Online", "Type", "RsServerIP")},
                 "T2UServer (P2P)": t2u, "CloudUpgrader.autoCheck": c.call("CloudUpgrader.getAutoCheck").get("params"),
                 "DeviceDiscovery": c.get_config("DeviceDiscovery")})
        elif args.action == "off":
            for name, t in (("VSP_PaaS", paas), ("T2UServer", t2u)):
                (backup_dir() / f"{name}-{datetime.now():%Y%m%d-%H%M%S}.json").write_text(json.dumps(t))
                t["Enable"] = False
                c.set_config(name, t)
            print("Nube y P2P desactivados (copias en local/backups).")


def cmd_osd(args):
    """Textos sobre el vídeo. El logo de Imou es el 'OSD común' (VideoWidget.CommonOsdEnable):
    al apagarlo, en su esquina se ve el título del canal (ChannelTitle.Name)."""
    with client(args) as c:
        vw, ct = c.get_config("VideoWidget"), c.get_config("ChannelTitle")
        if args.name is None and args.logo is None and args.time is None:
            out({"logo Imou": vw[0]["CommonOsdEnable"], "nombre": ct[0]["Name"],
                 "nombre visible": vw[0]["ChannelTitle"]["EncodeBlend"],
                 "fecha/hora visible": vw[0]["TimeTitle"]["EncodeBlend"]})
            return
        stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
        (backup_dir() / f"VideoWidget-{stamp}.json").write_text(json.dumps(vw))
        (backup_dir() / f"ChannelTitle-{stamp}.json").write_text(json.dumps(ct))
        if args.name is not None:
            ct[0]["Name"] = args.name
            c.set_config("ChannelTitle", ct)
            show = args.name != ""
            vw[0]["ChannelTitle"]["EncodeBlend"] = vw[0]["ChannelTitle"]["PreviewBlend"] = show
            if show and args.logo is None:
                vw[0]["CommonOsdEnable"] = False  # el nombre ocupa la esquina del logo
        if args.logo is not None:
            vw[0]["CommonOsdEnable"] = args.logo == "on"
        if args.time is not None:
            vw[0]["TimeTitle"]["EncodeBlend"] = vw[0]["TimeTitle"]["PreviewBlend"] = args.time == "on"
        c.set_config("VideoWidget", vw)
        print("OK (copias en local/backups).")


def health_check(host: str, user: str, pwd: str) -> dict:
    """Revisión de una cámara. Devuelve {'host', 'nombre', 'problemas': [...], 'datos': {...}}."""
    r = {"host": host, "nombre": "?", "problemas": [], "datos": {}}
    try:
        with dvrip.Client(host, user, pwd, timeout=20) as c:
            r["nombre"] = c.get_config("ChannelTitle")[0].get("Name") or c.result("magicBox.getSerialNo")["sn"]
            ntp, loc = c.get_config("NTP"), c.get_config("Locales")
            cam = datetime.strptime(c.result("global.getCurrentTime")["time"], "%Y-%m-%d %H:%M:%S")
            exp = datetime.strptime(dvrip.camera_local_now(ntp["TimeZone"], dvrip.dst_active(loc, ntp["TimeZone"])),
                                    "%Y-%m-%d %H:%M:%S")
            drift = (cam - exp).total_seconds()
            r["datos"]["desfase_s"] = int(drift)
            if abs(drift) > 120:
                r["problemas"].append(f"hora desviada {int(drift)} s")
            if not ntp.get("Enable"):
                r["problemas"].append("NTP desactivado")
            if not loc.get("DSTEnable"):
                r["problemas"].append("sin horario de verano")
            st = c.call("storage.getDeviceAllInfo")
            sd = [d for i in ((st.get("params") or {}).get("info") or []) for d in i.get("Detail", [])]
            if not sd:
                r["datos"]["sd"] = "sin microSD"  # informativo: hay modelos que se usan sin tarjeta
            for d in sd:
                pct = 100 * d["UsedBytes"] / max(1, d["TotalBytes"])
                r["datos"]["sd"] = f'{d["UsedBytes"] / 1e9:.1f}/{d["TotalBytes"] / 1e9:.1f} GB ({pct:.0f} %)'
                if d.get("IsError"):
                    r["problemas"].append("error en la microSD")
            if not c.get_config("MediaGlobal").get("OverWrite", True) and sd and pct > 90:
                r["problemas"].append("SD casi llena y sin sobrescritura")
            if c.get_config("VSP_PaaS").get("Enable"):
                r["problemas"].append("nube Imou ACTIVADA")
            if c.get_config("T2UServer").get("Enable"):
                r["problemas"].append("P2P ACTIVADO")
            if not c.get_config("MotionDetect")[0].get("Enable"):
                r["problemas"].append("detección de movimiento apagada")
            r["datos"]["red"] = ", ".join(i["Name"] for i in c.result("netApp.getNetInterfaces")["netInterface"]
                                          if i.get("ConnStatus") == "Connected")
    except Exception as e:  # noqa: BLE001 — cualquier fallo es un problema a reportar
        r["problemas"].append(f"sin conexión / error: {e}")
    return r


KNOWN_FILE = Path("local/known_cameras.json")


def cmd_health(args):
    """Revisa las cámaras de la red y también las que se vieron alguna vez (local/known_cameras.json):
    si una conocida desaparece, se avisa."""
    known = json.loads(KNOWN_FILE.read_text()) if KNOWN_FILE.exists() else {}
    if args.host or args.mac or args.serial:
        targets = {"?": resolve_host(args)}
    else:
        targets = {}
        for d in dhip.discover():
            if d.initialized and d.serial not in targets:
                targets[d.serial] = d.ip
        for serial, k in known.items():  # conocidas que no han respondido al descubrimiento
            targets.setdefault(serial, k["ip"])
        for ip in args.expect or []:
            if ip not in targets.values():
                targets[f"esperada {ip}"] = ip
    pwd = password(args)
    results = []
    for serial, h in targets.items():
        r = health_check(h, args.user, pwd)
        r["serie"] = serial
        if r["nombre"] == "?" and serial in known:
            r["nombre"] = known[serial].get("nombre") or "?"
        results.append(r)
        if serial in known or not serial.startswith(("?", "esperada")):
            if not any(p.startswith("sin conexión") for p in r["problemas"]):
                known[serial] = {"ip": h, "nombre": r["nombre"], "visto": f"{datetime.now():%Y-%m-%d %H:%M}"}
        time.sleep(1)  # la cámara se satura con ráfagas
    if not (args.host or args.mac or args.serial):
        KNOWN_FILE.parent.mkdir(parents=True, exist_ok=True)
        KNOWN_FILE.write_text(json.dumps(known, indent=1, ensure_ascii=False))
    if args.json:
        out(results)
    else:
        for r in results:
            estado = "OK" if not r["problemas"] else "PROBLEMAS: " + "; ".join(r["problemas"])
            if any(p.startswith("sin conexión") for p in r["problemas"]) and r["serie"] in known:
                estado += f' (última vez vista: {known[r["serie"]]["visto"]})'
            datos = "  ".join(f"{k}={v}" for k, v in r["datos"].items())
            print(f'{r["host"]:<15} {r["nombre"]:<15} {estado}' + (f'\n{"":<15} {datos}' if datos else ""))
    sys.exit(1 if any(r["problemas"] for r in results) else 0)


def all_hosts(args) -> list[str]:
    """La cámara indicada, o todas las inicializadas de la red (una IP por número de serie)."""
    if args.host or args.mac or args.serial:
        return [resolve_host(args)]
    seen = {}
    for d in dhip.discover():
        if d.initialized and d.serial not in seen:
            seen[d.serial] = d.ip
    # Algunas cámaras (p. ej. IPC-A43) no siempre contestan al descubrimiento: añadir las ya conocidas
    # (local/known_cameras.json, lo mantiene `imou health`) si su puerto 37777 responde.
    known = json.loads(KNOWN_FILE.read_text()) if KNOWN_FILE.exists() else {}
    for serial, k in known.items():
        if serial not in seen and k.get("ip") not in seen.values():
            try:
                socket.create_connection((k["ip"], 37777), 2).close()
                seen[serial] = k["ip"]
            except OSError:
                pass
    if not seen:
        sys.exit("No encuentro cámaras inicializadas; usa --host")
    return list(seen.values())


def _safe(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name.strip()) or "camara"


def cmd_timelapse(args):
    hosts, pwd = all_hosts(args), password(args)
    names = {}
    for h in hosts:
        with dvrip.Client(h, args.user, pwd) as c:
            names[h] = _safe(c.get_config("ChannelTitle")[0].get("Name") or c.result("magicBox.getSerialNo")["sn"])
    n = 0
    print(f"Foto cada {args.every} s de: " + ", ".join(f"{names[h]} ({h})" for h in hosts) + ". Ctrl+C para parar.")
    try:
        while args.count is None or n < args.count:
            t0 = time.time()
            for h in hosts:
                d = Path(args.dir) / names[h]
                d.mkdir(parents=True, exist_ok=True)
                f = d / f"{datetime.now():%Y%m%d-%H%M%S}.jpg"
                try:
                    onvif.snapshot(h, args.user, pwd, str(f))
                except Exception as e:  # noqa: BLE001 — una foto fallida no detiene el timelapse
                    print(f"{h}: {e}", file=sys.stderr)
            n += 1
            if args.count is None or n < args.count:
                time.sleep(max(0, args.every - (time.time() - t0)))
    except KeyboardInterrupt:
        pass
    print(f"{n} rondas guardadas en {args.dir}/. Vídeo: ffmpeg -framerate 24 -pattern_type glob "
          f"-i '{args.dir}/NOMBRE/*.jpg' timelapse.mp4")


def cmd_go2rtc(args):
    """Configuración para go2rtc (vídeo en directo en el navegador, WebRTC). La contraseña no se escribe:
    go2rtc la toma de la variable de entorno IMOU_PASS."""
    hosts, pwd = all_hosts(args), password(args)
    lines = ["# go2rtc.yaml generado por imoulocal. Arrancar con: IMOU_PASS='...' go2rtc -c go2rtc.yaml",
             "# Interfaz: http://127.0.0.1:1984", "api:", '  listen: "127.0.0.1:1984"', "streams:"]
    for h in hosts:
        with dvrip.Client(h, args.user, pwd) as c:
            name = _safe(c.get_config("ChannelTitle")[0].get("Name") or h).lower()
        base = f"rtsp://{args.user}:${{IMOU_PASS}}@{h}:554/cam/realmonitor?channel=1"
        lines += [f"  {name}:", f"    - {base}&subtype=0", f"  {name}_sub:", f"    - {base}&subtype=1"]
    text = "\n".join(lines) + "\n"
    if args.output:
        Path(args.output).write_text(text)
        print(f"Guardado en {args.output}")
    else:
        print(text, end="")


def cmd_frigate(args):
    """frigate.yml para Frigate (NVR con detección local de personas). La contraseña no se escribe: Frigate la
    toma de la variable de entorno FRIGATE_RTSP_PASSWORD. Sin probar con un Frigate real."""
    hosts, pwd = all_hosts(args), password(args)
    cams = []
    for h in hosts:
        with dvrip.Client(h, args.user, pwd) as c:
            name = _safe(c.get_config("ChannelTitle")[0].get("Name") or h).lower()
            ev = c.get_config("Encode")[0]["ExtraFormat"][0]["Video"]
        cams.append((name, h, ev["Width"], ev["Height"]))
    base = "rtsp://{u}:{{FRIGATE_RTSP_PASSWORD}}@{h}:554/cam/realmonitor?channel=1&subtype={s}"
    L = ["# frigate.yml generado por imoulocal (sin probar con un Frigate real; revisa la versión de Frigate).",
         "# Arranque: FRIGATE_RTSP_PASSWORD='...' en el entorno del contenedor.",
         "mqtt:", "  enabled: false", "", "go2rtc:", "  streams:"]
    for name, h, _, _ in cams:
        L += [f"    {name}:", f"      - {base.format(u=args.user, h=h, s=0)}",
              f"    {name}_sub:", f"      - {base.format(u=args.user, h=h, s=1)}"]
    L += ["", "objects:", "  track: [person]", "", "record:", "  enabled: true", "", "snapshots:", "  enabled: true",
          "", "cameras:"]
    for name, h, w, hh in cams:
        L += [f"  {name}:", "    ffmpeg:", "      inputs:",
              f"        - path: rtsp://127.0.0.1:8554/{name}", "          input_args: preset-rtsp-restream",
              "          roles: [record]",
              f"        - path: rtsp://127.0.0.1:8554/{name}_sub", "          input_args: preset-rtsp-restream",
              "          roles: [detect]",
              "    detect:", f"      width: {w}", f"      height: {hh}", "      fps: 5"]
    text = "\n".join(L) + "\n"
    if args.output:
        Path(args.output).write_text(text)
        print(f"Guardado en {args.output}")
    else:
        print(text, end="")


def cmd_schedule(args):
    """Prepara la ejecución automática (no instala nada): unidades systemd de usuario + líneas de cron +
    archivo de entorno para la contraseña. Muestra cómo activarlo."""
    out = Path(args.dir)
    out.mkdir(parents=True, exist_ok=True)
    repo = Path(__file__).resolve().parent.parent
    py = sys.executable
    envf = Path(args.env_file).expanduser()
    run = f"cd {repo} && {py} -m imoulocal.cli"
    (out / "imoulocal.env.ejemplo").write_text(
        "# Copia este archivo a " + str(envf) + " , pon la contraseña y protégelo: chmod 600\n"
        "IMOU_PASS=PON_AQUI_LA_CONTRASEÑA\n")
    (out / "imou-watch.service").write_text(
        "[Unit]\nDescription=imoulocal: vigilancia de las cámaras (foto + registro en cada detección)\n"
        "After=network-online.target\n\n[Service]\n"
        f"EnvironmentFile={envf}\nWorkingDirectory={repo}\n"
        f"ExecStart={py} -m imoulocal.cli watch {Path(args.alerts).resolve()}\n"
        "Restart=always\nRestartSec=60\n\n[Install]\nWantedBy=default.target\n")
    for name, desc, cmd, when in (
            ("imou-health", "revisión de las cámaras", f"health >> {Path(args.logs).resolve()}/health.log 2>&1",
             "hourly"),
            ("imou-download", "copia de las grabaciones de la microSD",
             f"download {Path(args.copies).resolve()} >> {Path(args.logs).resolve()}/download.log 2>&1",
             "*-*-* 03:00:00")):
        (out / f"{name}.service").write_text(
            f"[Unit]\nDescription=imoulocal: {desc}\n\n[Service]\nType=oneshot\nEnvironmentFile={envf}\n"
            f"WorkingDirectory={repo}\nExecStart=/bin/sh -c '{py} -m imoulocal.cli {cmd}'\n")
        (out / f"{name}.timer").write_text(
            f"[Unit]\nDescription=imoulocal: {desc} (programado)\n\n[Timer]\nOnCalendar={when}\n"
            "Persistent=true\n\n[Install]\nWantedBy=timers.target\n")
    (out / "crontab.txt").write_text(
        "# Alternativa con cron (crontab -e). Carga la contraseña del archivo de entorno.\n"
        f"0 * * * * set -a; . {envf}; {run} health >> {Path(args.logs).resolve()}/health.log 2>&1\n"
        f"0 3 * * * set -a; . {envf}; {run} download {Path(args.copies).resolve()} >> "
        f"{Path(args.logs).resolve()}/download.log 2>&1\n"
        f"@reboot sleep 60; set -a; . {envf}; {run} watch {Path(args.alerts).resolve()} >> "
        f"{Path(args.logs).resolve()}/watch.log 2>&1\n")
    print(f"""Archivos preparados en {out}/ (no se ha instalado nada).

Para activarlo con systemd de usuario:
  mkdir -p {envf.parent} {Path(args.logs).resolve()}
  cp {out}/imoulocal.env.ejemplo {envf} && chmod 600 {envf} && nano {envf}
  mkdir -p ~/.config/systemd/user && cp {out}/imou-*.service {out}/imou-*.timer ~/.config/systemd/user/
  systemctl --user daemon-reload
  systemctl --user enable --now imou-watch.service imou-health.timer imou-download.timer
  loginctl enable-linger $USER      # para que funcione sin sesión iniciada

O con cron: ver {out}/crontab.txt""")


COPY_FORBIDDEN = {"Network", "WLan", "NetWorkConfig", "AccessFilter", "ChannelTitle", "UPnP", "DVRIP",
                  "Multicast", "RTSP", "Email", "VSP_PaaS", "T2UServer"}


def cmd_copy_config(args):
    """Copia secciones de configuración de una cámara a otras (con copia previa en cada destino)."""
    pwd = password(args)
    bad = [s for s in args.sections if s in COPY_FORBIDDEN]
    if bad:
        sys.exit(f"No copio {bad}: son propias de cada cámara (red, nombre, identidad).")
    with dvrip.Client(args.source, args.user, pwd) as c:
        src = {s: c.get_config(s) for s in args.sections}
    for dst in args.to:
        with dvrip.Client(dst, args.user, pwd) as c:
            for s, table in src.items():
                old = c.get_config(s)
                (backup_dir() / f"{s}-{dst}-{datetime.now():%Y%m%d-%H%M%S}.json").write_text(json.dumps(old))
                if old == table:
                    print(f"{dst} {s}: ya igual")
                    continue
                c.set_config(s, table)
                print(f"{dst} {s}: copiado" + ("" if c.get_config(s) == table else " (la cámara ajustó algunos valores)"))
        time.sleep(1)


DETECTION_CODES = {"SmartMotionHuman", "SmartMotionVehicle", "VideoMotion", "AudioAnomaly", "AudioMutation",
                   "CrossLineDetection", "CrossRegionDetection"}
# Nombres según la documentación de Dahua; solo VideoMotion y SmartMotionHuman se han visto llegar de verdad.
SYSTEM_CODES = {"StorageLowSpace", "StorageFailure", "StorageNotExist", "NetAbort", "IPConflict", "LoginFailure"}
EVENT_LABELS = {"SmartMotionHuman": "persona", "VideoMotion": "movimiento", "AudioAnomaly": "ruido anómalo",
                "AudioMutation": "cambio brusco de sonido", "StorageLowSpace": "microSD casi llena",
                "StorageFailure": "error de microSD", "StorageNotExist": "sin microSD", "NetAbort": "red caída",
                "IPConflict": "conflicto de IP", "LoginFailure": "contraseña fallida"}


def start_events(notification: dict | None, codes: set[str]) -> list[tuple[str, str]]:
    """De una notificación de eventManager, los eventos 'Start' con código en `codes` → [(hora, código)]."""
    out_ = []
    for e in ((notification or {}).get("params") or {}).get("eventList", []):
        if e.get("Code") in codes and e.get("Action") == "Start":
            out_.append(((e.get("Data") or {}).get("LocaleTime", ""), e["Code"]))
    return out_


def cmd_watch(args):
    """Vigila todas las cámaras (o --host) a la vez. En cada evento de inicio guarda una foto en
    DIR/<cámara>/ y una línea en DIR/eventos.log (hora de la cámara). Reconecta solo si una cámara se cae."""
    import threading
    hosts, pwd = all_hosts(args), password(args)
    codes = set(args.codes.split(","))
    out_dir = Path(args.dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_lock = threading.Lock()

    def log(line):
        with log_lock:
            print(line, flush=True)
            with open(out_dir / "eventos.log", "a") as f:
                f.write(line + "\n")

    def watch(host):
        name, cam_now = host, lambda: f"{datetime.now():%Y-%m-%d %H:%M:%S}"
        while True:
            try:
                with dvrip.Client(host, args.user, pwd) as c:
                    name = _safe(c.get_config("ChannelTitle")[0].get("Name") or host)
                    tz = c.get_config("NTP")["TimeZone"]
                    loc = c.get_config("Locales")
                    cam_now = lambda: dvrip.camera_local_now(tz, dvrip.dst_active(loc, tz))  # noqa: E731
                    obj = c.instance("eventManager.factory.instance")
                    c.result("eventManager.attach", {"codes": ["All"]}, obj)
                    log(f"{cam_now()}  {name:<14} vigilando ({host})")
                    last_ka = time.time()
                    while True:
                        for when, code in start_events(c.recv_notification(5), codes):
                            when = when or cam_now()
                            foto = ""
                            if not args.no_snapshot and code in DETECTION_CODES:
                                d = out_dir / name
                                d.mkdir(exist_ok=True)
                                f = d / f"{when.replace(':', '.').replace(' ', '_')}_{code}.jpg"
                                try:
                                    try:
                                        onvif.snapshot(host, args.user, pwd, str(f))
                                    except Exception:  # noqa: BLE001 — p. ej. IPC-A22E: sin foto HTTP (404)
                                        if not shutil.which("ffmpeg"):
                                            raise
                                        subprocess.run(["ffmpeg", "-loglevel", "error", "-rtsp_transport", "tcp",
                                                        "-y", "-i", rtsp.live_url(host, args.user, pwd, subtype=1),
                                                        "-frames:v", "1", str(f)], check=True, timeout=20)
                                    foto = f"  foto {f.relative_to(out_dir)}"
                                except Exception as ex:  # noqa: BLE001
                                    foto = f"  (sin foto: {ex})"
                            log(f"{when}  {name:<14} {code} ({EVENT_LABELS.get(code, '?')}){foto}")
                        if time.time() - last_ka > 30:
                            c.keepalive(); last_ka = time.time()
            except Exception as e:  # noqa: BLE001 — reconectar
                log(f"{cam_now()}  {name:<14} desconectada ({e}); reintento en 60 s")
                time.sleep(60)

    for h in hosts:
        threading.Thread(target=watch, args=(h,), daemon=True).start()
        time.sleep(1)
    print(f"Vigilando {len(hosts)} cámaras ({', '.join(sorted(codes))}). Registro en {out_dir}/eventos.log. "
          "Ctrl+C para salir.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


def cmd_ptz(args):
    from . import ptz
    with ptz.PTZ(resolve_host(args), args.user, password(args), via=args.via) as p:
        a = args.action
        if a == "info":
            out(p.info())
        elif a == "status":
            out(p.status())
        elif a == "move":
            if not args.arg:
                sys.exit(f"Indica dirección: {', '.join(ptz.DIRECTIONS)}")
            p.move(args.arg, args.speed, args.seconds)
            print(f"Movido {args.arg} {args.seconds} s (vía {p.backend})")
        elif a == "stop":
            p.stop(); print("Parado")
        elif a == "presets":
            out(p.presets())
        elif a == "goto":
            p.goto(args.arg); print(f"Yendo a {args.arg}")
        elif a == "save":
            print("Guardado como", p.save(args.arg, args.name or ""))
        elif a == "pos":  # imou ptz pos 177.1,0
            pan, _, tilt = (args.arg or "").partition(",")
            p.goto_position(float(pan), float(tilt or 0)); print(f"Yendo a giro {pan}°, inclinación {tilt or 0}°")


def cmd_ftpserver(args):
    """Servidor FTP mínimo para que las cámaras suban grabaciones/fotos a este PC (web → Ajustes → Subida FTP)."""
    from . import ftpserver
    pwd = os.environ.get("IMOU_FTP_PASS") or getpass.getpass("Contraseña FTP para las cámaras: ")
    if len(pwd) < 8:
        sys.exit("Usa una contraseña FTP de al menos 8 caracteres (distinta de la de las cámaras).")
    lo, _, hi = args.pasv_ports.partition("-")
    ftpserver.serve(args.dir, args.ftp_user, pwd, bind=args.bind, port=args.port, allow=args.allow,
                    pasv_ports=(int(lo), int(hi or lo)))


def cmd_smtpserver(args):
    """Servidor de correo local: recibe los avisos de las cámaras y guarda las fotos (web → Ajustes → Correo)."""
    from . import smtpserver
    pwd = None
    if args.smtp_user:
        pwd = os.environ.get("IMOU_SMTP_PASS") or getpass.getpass("Contraseña SMTP para las cámaras: ")
    smtpserver.serve(args.dir, args.smtp_user, pwd, bind=args.bind, port=args.port, allow=args.allow)


def cmd_users(args):
    with client(args) as c:
        out(dvrip.redact({"usuarios": c.result("userManager.getUserInfoAll")["users"],
                          "conectados": c.result("userManager.getActiveUserInfoAll")["users"],
                          "contacto_recuperacion": c.result("PasswdFind.getContact")}))


def cmd_web(args):
    from . import web
    if args.host or args.mac or args.serial:
        hosts = [resolve_host(args)]
    else:  # sin cámara indicada: todas las inicializadas que aparezcan en la red (una IP por serie)
        seen = {}
        for d in dhip.discover():
            if d.initialized and d.serial not in seen:
                seen[d.serial] = d.ip
        hosts = list(seen.values())
        if not hosts:
            sys.exit("No encuentro cámaras inicializadas; usa --host")
        web.serve(hosts, args.user, password(args), bind=args.bind, port=args.port, serials=seen,
                  rediscover_every=args.rediscover)
        return
    web.serve(hosts, args.user, password(args), bind=args.bind, port=args.port)


def cmd_reboot(args):
    if not args.yes:
        sys.exit("Añade --yes para reiniciar la cámara")
    with client(args) as c:
        print(c.call("magicBox.reboot"))


def cmd_methods(args):
    with client(args) as c:
        for s in args.services:
            print(f"== {s}")
            for m in c.list_methods(s):
                flag = "  ⚠ PELIGROSO" if m in DANGEROUS else ""
                print("  ", m, flag)


def cmd_call(args):
    if args.method in DANGEROUS and not args.i_know_what_im_doing:
        sys.exit(f"{args.method} puede dañar la cámara o borrar datos. Usa --i-know-what-im-doing si de verdad quieres.")
    params = json.loads(args.params) if args.params else None
    with client(args) as c:
        obj = c.instance(args.instance) if args.instance else None
        r = c.call(args.method, params, obj, timeout=args.timeout)
        out(r if args.show_secrets else dvrip.redact(r))


# --------------------------------------------------------------------------- argparse
def main(argv=None):
    p = argparse.ArgumentParser(prog="imou", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", help="IP de la cámara")
    p.add_argument("--mac", help="MAC de la cámara (se resuelve la IP por descubrimiento)")
    p.add_argument("--serial", help="número de serie (se resuelve la IP por descubrimiento)")
    p.add_argument("--user", default="admin")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("discover", help="buscar cámaras en la red (sin login)")
    s.add_argument("--timeout", type=float, default=5); s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_discover)

    s = sub.add_parser("init", help="poner contraseña a una cámara sin inicializar (sin login)")
    s.add_argument("mac_target", metavar="MAC"); s.add_argument("--mail")
    s.set_defaults(fn=lambda a: (setattr(a, "mac", a.mac_target), cmd_init(a)))

    sub.add_parser("info", help="resumen del dispositivo").set_defaults(fn=cmd_info)

    s = sub.add_parser("config", help="leer/escribir configuración (configManager)")
    s.add_argument("action", choices=["list", "get", "set", "default", "backup"])
    s.add_argument("name", nargs="?")
    s.add_argument("assign", nargs="*", help="ruta=valor, p. ej. TimeZone=1  wlan0.Enable=false")
    s.add_argument("--file", help="JSON completo para set")
    s.add_argument("--show-secrets", action="store_true")
    s.set_defaults(fn=cmd_config)

    s = sub.add_parser("wifi", help="WiFi de la cámara")
    s.add_argument("action", choices=["scan", "status", "set"]); s.add_argument("ssid", nargs="?")
    s.add_argument("--encryption", default="WPA-PSK-AES")
    s.set_defaults(fn=cmd_wifi)

    s = sub.add_parser("time", help="hora de la cámara")
    s.add_argument("action", choices=["get", "sync"])
    s.add_argument("--dst", action="store_true", help="forzar +1 h (normalmente no hace falta: se aplican las reglas DST de la cámara)")
    s.set_defaults(fn=cmd_time)

    s = sub.add_parser("recordings", help="listar grabaciones de la microSD")
    s.add_argument("--since", help="'AAAA-MM-DD HH:MM:SS' (por defecto: hace 24 h)")
    s.add_argument("--to"); s.add_argument("--type", default="dav", choices=["dav", "jpg"])
    s.add_argument("--event", help="p. ej. VideoMotion"); s.add_argument("--limit", type=int, default=200)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_recordings)

    s = sub.add_parser("url", help="URLs RTSP (directo, reproducción, archivo)")
    s.add_argument("kind", choices=["live", "playback", "file"])
    s.add_argument("--subtype", type=int, default=0); s.add_argument("--start"); s.add_argument("--end")
    s.add_argument("--path"); s.add_argument("--with-password", action="store_true")
    s.add_argument("--check", action="store_true", help="comprobar con RTSP DESCRIBE")
    s.set_defaults(fn=cmd_url)

    s = sub.add_parser("snapshot", help="guardar una foto JPEG (640x480 por ONVIF; --full = 2560x1440 vía RTSP)")
    s.add_argument("output", nargs="?", default="snapshot.jpg")
    s.add_argument("--full", action="store_true", help="fotograma del flujo principal (necesita PyAV o ffmpeg)")
    s.set_defaults(fn=cmd_snapshot)

    s = sub.add_parser("onvif", help="consultas ONVIF (puerto 80)")
    s.add_argument("action", choices=["info", "services", "profiles", "network", "time", "users", "scopes", "raw"])
    s.add_argument("--service", default="device_service", help="para raw")
    s.add_argument("--body", help="XML del cuerpo SOAP, para raw"); s.add_argument("--xml", action="store_true")
    s.set_defaults(fn=cmd_onvif)

    s = sub.add_parser("record", help="guardar vídeo en .ts (directo, intervalo o archivo SD); sin ffmpeg")
    s.add_argument("output"); s.add_argument("--seconds", type=int)
    s.add_argument("--subtype", type=int, default=0, help="0 = principal (H.265), 1 = secundario (H.264)")
    s.add_argument("--no-audio", action="store_true")
    s.add_argument("--start"); s.add_argument("--end"); s.add_argument("--path")
    s.set_defaults(fn=cmd_record)

    s = sub.add_parser("events", help="ver eventos en directo (movimiento, etc.)")
    s.add_argument("--codes", default="All")
    s.set_defaults(fn=cmd_events)

    s = sub.add_parser("cloud", help="estado de la nube Imou / P2P, o desactivarla")
    s.add_argument("action", choices=["status", "off"])
    s.set_defaults(fn=cmd_cloud)

    s = sub.add_parser("health", help="revisar todas las cámaras (hora, SD, nube, NTP…); código 1 si hay problemas")
    s.add_argument("--json", action="store_true")
    s.add_argument("--expect", nargs="*", metavar="IP", help="IPs que deben estar (avisa si falta alguna)")
    s.set_defaults(fn=cmd_health)

    s = sub.add_parser("download", help="copiar grabaciones de la microSD (todas las cámaras o --host) a DIR")
    s.add_argument("dir")
    s.add_argument("--since", help="'AAAA-MM-DD HH:MM:SS' hora de la cámara (por defecto: hace 24 h)")
    s.add_argument("--to"); s.add_argument("--event", help="p. ej. VideoMotion")
    s.add_argument("--limit", type=int, default=1000)
    s.set_defaults(fn=cmd_download)

    s = sub.add_parser("watch", help="vigilar todas las cámaras: foto + registro en cada detección")
    s.add_argument("dir")
    s.add_argument("--codes", default="SmartMotionHuman,AudioAnomaly,AudioMutation," + ",".join(sorted(SYSTEM_CODES)),
                   help="eventos a registrar (coma). Por defecto: personas, sonido y avisos del sistema. "
                        "Añade VideoMotion para cualquier movimiento")
    s.add_argument("--no-snapshot", action="store_true")
    s.set_defaults(fn=cmd_watch)

    s = sub.add_parser("ptz", help="girar/inclinar/zoom y posiciones guardadas (cámaras motorizadas)")
    s.add_argument("action", choices=["info", "status", "move", "stop", "presets", "goto", "save", "pos"])
    s.add_argument("arg", nargs="?", help="move: up/down/left/right/upleft/…/zoomin/zoomout; goto/save: preset; pos: GIRO,INCLINACIÓN en grados")
    s.add_argument("--speed", type=float, default=0.5, help="0..1"); s.add_argument("--seconds", type=float, default=0.5)
    s.add_argument("--name", help="save (ONVIF): nombre del preset")
    s.add_argument("--via", choices=["auto", "dahua", "onvif"], default="auto")
    s.set_defaults(fn=cmd_ptz)

    s = sub.add_parser("ftpserver", help="servidor FTP local para recibir grabaciones de las cámaras")
    s.add_argument("dir"); s.add_argument("--port", type=int, default=2121)
    s.add_argument("--bind", default="0.0.0.0"); s.add_argument("--ftp-user", default="camaras")
    s.add_argument("--pasv-ports", default="50100-50109", help="puertos de datos (ábrelos en el firewall)")
    s.add_argument("--allow", nargs="*", metavar="IP/RED", help="solo estas IPs o redes (recomendado)")
    s.set_defaults(fn=cmd_ftpserver)

    s = sub.add_parser("smtpserver", help="servidor de correo local para recibir los avisos con foto de las cámaras")
    s.add_argument("dir"); s.add_argument("--port", type=int, default=2525)
    s.add_argument("--bind", default="0.0.0.0")
    s.add_argument("--smtp-user", help="exigir usuario (la contraseña se pide o se toma de IMOU_SMTP_PASS)")
    s.add_argument("--allow", nargs="*", metavar="IP/RED", help="solo estas IPs o redes (recomendado)")
    s.set_defaults(fn=cmd_smtpserver)

    s = sub.add_parser("frigate", help="generar frigate.yml (NVR con detección local de personas)")
    s.add_argument("-o", "--output"); s.set_defaults(fn=cmd_frigate)

    s = sub.add_parser("schedule", help="preparar ejecución automática de watch/health/download (no instala nada)")
    s.add_argument("dir", nargs="?", default="local/schedule")
    s.add_argument("--env-file", default="~/.config/imoulocal/env")
    s.add_argument("--alerts", default="local/alertas"); s.add_argument("--copies", default="local/copias")
    s.add_argument("--logs", default="local/logs")
    s.set_defaults(fn=cmd_schedule)

    s = sub.add_parser("timelapse", help="foto periódica de todas las cámaras (o --host) en DIR/<nombre>/")
    s.add_argument("dir"); s.add_argument("--every", type=int, default=300, help="segundos entre fotos")
    s.add_argument("--count", type=int, help="número de rondas (por defecto, sin fin)")
    s.set_defaults(fn=cmd_timelapse)

    s = sub.add_parser("go2rtc", help="generar go2rtc.yaml para ver las cámaras en directo en el navegador")
    s.add_argument("-o", "--output"); s.set_defaults(fn=cmd_go2rtc)

    s = sub.add_parser("copy-config", help="copiar secciones de configuración de una cámara a otras")
    s.add_argument("sections", nargs="+", help="p. ej. Locales NTP MotionDetect")
    s.add_argument("--from", dest="source", required=True, metavar="IP")
    s.add_argument("--to", nargs="+", required=True, metavar="IP")
    s.set_defaults(fn=cmd_copy_config)

    s = sub.add_parser("osd", help="textos sobre el vídeo: quitar el logo Imou, poner nombre/ubicación")
    s.add_argument("--name", help='nombre a mostrar (quita el logo); "" para ocultarlo')
    s.add_argument("--logo", choices=["on", "off"])
    s.add_argument("--time", choices=["on", "off"], help="fecha y hora")
    s.set_defaults(fn=cmd_osd)

    sub.add_parser("users", help="usuarios y sesiones").set_defaults(fn=cmd_users)

    s = sub.add_parser("web", help="interfaz web local (http://127.0.0.1:8080); sin --host incluye todas las cámaras")
    s.add_argument("--bind", default="127.0.0.1"); s.add_argument("--port", type=int, default=8080)
    s.add_argument("--rediscover", type=int, default=300, metavar="S",
                   help="sin --host: buscar cámaras nuevas cada S segundos (0 = no)")
    s.set_defaults(fn=cmd_web)

    s = sub.add_parser("reboot", help="reiniciar la cámara"); s.add_argument("--yes", action="store_true")
    s.set_defaults(fn=cmd_reboot)

    s = sub.add_parser("methods", help="listar métodos RPC de servicios (listMethod)")
    s.add_argument("services", nargs="+")
    s.set_defaults(fn=cmd_methods)

    s = sub.add_parser("call", help="llamada RPC cruda (avanzado)")
    s.add_argument("method"); s.add_argument("params", nargs="?")
    s.add_argument("--instance", help="método factory para crear objeto, p. ej. mediaFileFind.factory.create")
    s.add_argument("--timeout", type=float); s.add_argument("--show-secrets", action="store_true")
    s.add_argument("--i-know-what-im-doing", action="store_true")
    s.set_defaults(fn=cmd_call)

    args = p.parse_args(argv)
    from .ptz import PTZError
    try:
        args.fn(args)
    except (dvrip.DahuaError, PTZError, onvif.OnvifFault) as e:
        sys.exit(f"Error: {e}")


if __name__ == "__main__":
    main()
