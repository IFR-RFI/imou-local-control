"""imou — local control of Imou/Dahua cameras without cloud or apps.

Credentials: --user (admin by default) and the password in the IMOU_PASS variable
or prompted for. The camera is given with --host IP, --serial SERIAL or --mac MAC (it is searched automatically).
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

# Methods that can leave the camera unusable or erase data. `imou call` refuses
# to run them unless --i-know-what-im-doing is given.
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


# --------------------------------------------------------------------------- utilities
def out(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def password(args) -> str:
    return os.environ.get("IMOU_PASS") or getpass.getpass(f"Password for {args.user}: ")


def resolve_host(args) -> str:
    if args.host:
        return args.host
    if args.mac or args.serial:
        for d in dhip.discover():
            if (args.mac and d.mac == args.mac.lower()) or (args.serial and d.serial == args.serial):
                return d.ip
        sys.exit(f"Camera {args.mac or args.serial} not found (with cable+WiFi at the same time sometimes only"
                 " one interface responds: try --serial)")
    sys.exit("Specify --host IP, --serial SERIAL or --mac MAC")


def client(args) -> dvrip.Client:
    return dvrip.Client(resolve_host(args), args.user, password(args))


def set_path(obj, path: str, value):
    """Assigns value in obj following a path like 'wlan0.Network.DhcpEnable' or 'RTP.0.Port'."""
    parts = path.split(".")
    cur = obj
    for p in parts[:-1]:
        cur = cur[int(p)] if isinstance(cur, list) else cur[p]
    last = parts[-1]
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        if last not in cur:
            raise KeyError(f"'{last}' does not exist in the configuration (case-sensitive?)")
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


# --------------------------------------------------------------------------- commands
def cmd_discover(args):
    devs = dhip.discover(args.timeout)
    if args.json:
        out([{"ip": d.ip, "mac": d.mac, **d.info} for d in devs])
        return
    print(f"{'IP':16} {'MAC':18} {'MODEL':12} {'SERIAL':16} {'MASK':16} STATUS")
    for d in devs:
        st = {True: "initialized", False: "NOT INITIALIZED", None: "?"}[d.initialized]
        print(f"{d.ip:16} {d.mac:18} {d.model:12} {d.serial:16} {d.netmask:16} {st} ({d.init_raw})")


def cmd_init(args):
    d = dhip.find(args.mac)
    if not d:
        sys.exit("Camera with that MAC not found")
    print(f"Camera {d.ip} {d.model} {d.serial}: Init={d.init_raw}")
    if d.initialized is not False:
        sys.exit("It is not listed as uninitialized. Nothing to do.")
    while True:
        p1 = getpass.getpass("New admin password: ")
        if (e := dhip.validate_password(p1)):
            print(e); continue
        if p1 == getpass.getpass("Repeat: "):
            break
        print("Passwords do not match.")
    mail = args.mail if args.mail is not None else input("Recovery email (Enter = empty): ").strip()
    ok, resp = dhip.initialize(args.mac, p1, mail)
    for r in resp:
        print("response:", json.dumps(r, ensure_ascii=False))
    print("✅ Initialized" if ok else "❌ Not initialized")


def cmd_info(args):
    with client(args) as c:
        def get(method, key):  # each model/firmware has a different subset: whatever is missing is skipped
            r = c.call(method)
            return ((r.get("params") or {}).get(key)) if r.get("result") else None
        info = {k: v for k, v in {
            "type": get("magicBox.getDeviceType", "type"),
            "serial": get("magicBox.getSerialNo", "sn"),
            "firmware": get("magicBox.getSoftwareVersion", "version"),
            "hardware": get("magicBox.getHardwareVersion", "version"),
            "system": get("magicBox.getSystemInfoNew", "info"),
            "vendor": get("magicBox.getVendor", "Vendor"),
            "time": get("global.getCurrentTime", "time"),
            "interfaces": get("netApp.getNetInterfaces", "netInterface"),
            "storage": get("storage.getDeviceAllInfo", "info") or "no microSD",
            "connected_users": get("userManager.getActiveUserInfoAll", "users"),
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
            print(f"OK. Previous copy in {bf}")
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
            print(f"{n} sections saved to {d}  (includes WiFi keys: do not share it)")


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
            key = os.environ.get("IMOU_WIFI_PASS") or getpass.getpass(f"WiFi key for {args.ssid}: ")
            table = c.get_config("WLan")
            w = table["wlan0"]
            w.update({"Enable": True, "ConnectEnable": True, "LinkEnable": True, "SSID": args.ssid,
                      "KeyFlag": True, "KeyType": "ASCII", "Encryption": args.encryption, "KeyID": 0,
                      "Keys": [key, "", "", ""]})
            c.set_config("WLan", table)
            print("Configuration sent. The camera takes ~30 s to connect; use 'imou discover'.")


def cmd_time(args):
    with client(args) as c:
        if args.action == "get":
            ntp = c.get_config("NTP")
            out({"time": c.result("global.getCurrentTime")["time"], "TimeZone": ntp["TimeZone"],
                 "NTP": {k: ntp[k] for k in ("Enable", "Address", "Port", "UpdatePeriod")},
                 "DST": c.get_config("Locales")["DSTEnable"]})
        elif args.action == "sync":
            # global.setCurrentTime expects the camera's LOCAL time (verified). It is computed from the
            # UTC clock of this machine + the time zone configured in the camera.
            ntp = c.get_config("NTP")
            dst = args.dst or dvrip.dst_active(c.get_config("Locales"), ntp["TimeZone"])
            t = dvrip.camera_local_now(ntp["TimeZone"], dst)
            r = c.call("global.setCurrentTime", {"time": t, "tolerance": 5})
            print("setCurrentTime", t, "->", r.get("result"))
            print("camera time:", c.result("global.getCurrentTime")["time"])


def camera_window(c, since: str | None, to: str | None, hours: int = 24) -> tuple[str, str]:
    """Default interval in CAMERA time (recordings use its local time, not this machine's)."""
    if since and to:
        return since, to
    ntp = c.get_config("NTP")
    now = datetime.strptime(dvrip.camera_local_now(
        ntp["TimeZone"], dvrip.dst_active(c.get_config("Locales"), ntp["TimeZone"])), "%Y-%m-%d %H:%M:%S")
    return (since or (now - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S"),
            to or (now + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S"))


def find_recordings(c, start: str, end: str, ftype: str = "dav", event: str | None = None, limit: int = 1000):
    """Yields the microSD files between start and end (camera time), via mediaFileFind."""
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
        print("No results")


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
        # ONVIF snapshot over HTTP: no dependencies, fixed 640x480 resolution on this firmware.
        print("Saved to", onvif.snapshot(host, args.user, pwd, args.output))
        return
    url = rtsp.live_url(host, args.user, pwd, subtype=0)
    try:
        print("Saved to", rtsp.snapshot(url, args.output))
    except RuntimeError as e:
        if shutil.which("ffmpeg"):
            subprocess.run(["ffmpeg", "-loglevel", "error", "-rtsp_transport", "tcp", "-y", "-i", url,
                            "-frames:v", "1", args.output], check=True)
            print("Saved to", args.output)
        else:
            sys.exit(f"{e}  (or install ffmpeg; without --full the photo is 640x480 with no dependencies)")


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
    """Saves video (live, time range or SD file). Defaults to .ts with the built-in recorder
    (pure Python); for other formats (.mp4, .mkv) it uses ffmpeg if installed."""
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
            print("Without ffmpeg you can only record to .ts; change the extension or install ffmpeg.",
                  file=sys.stderr)
            sys.exit(2)
        from . import rtsprec
        if not args.seconds and not (args.path or args.start):
            print("Recording live until Ctrl+C…")
        try:
            with rtsprec.Session(url, args.user, pwd, timeout=10) as s:
                st = s.record(args.output, seconds=args.seconds, audio=not args.no_audio)
        except KeyboardInterrupt:
            st = None
        print(f"Saved to {args.output}" + (f" ({st['codec']}, {st['video_frames']} frames, "
                                              f"{st['bytes'] / 1e6:.1f} MB)" if st else ""))
        return
    auth_url = url.replace("rtsp://", f"rtsp://{args.user}:{pwd}@", 1)
    cmd = ["ffmpeg", "-loglevel", "error", "-rtsp_transport", "tcp", "-y", "-i", auth_url, "-c", "copy"]
    if args.seconds:
        cmd += ["-t", str(args.seconds)]
    subprocess.run(cmd + [args.output], check=True)
    print("Saved to", args.output)


def cmd_download(args):
    """Copies the microSD recordings to DIR/<camera>/<day>/, skipping ones already downloaded.
    They arrive at real-time speed (the camera does not speed up playback)."""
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
        print(f"{name} ({host}): {len(files)} recordings, {len(todo)} new (~{secs // 60} min to download)")
        for i, (f, dest) in enumerate(todo, 1):
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_suffix(".part")
            try:
                with rtsprec.Session(rtsp.file_url(host, f["FilePath"]), args.user, pwd, timeout=8) as s:
                    st = s.record(str(part), seconds=f["Duration"] + 30)
                part.rename(dest)
                grand += 1
                print(f"  [{i}/{len(todo)}] {dest.relative_to(args.dir)}  {st['bytes'] / 1e6:.1f} MB")
            except Exception as e:  # noqa: BLE001 — retried on the next run
                part.unlink(missing_ok=True)
                print(f"  [{i}/{len(todo)}] ERROR {f['FilePath']}: {e}", file=sys.stderr)
            time.sleep(1)
    print(f"Downloaded {grand} new recordings to {args.dir}/")


def cmd_events(args):
    with client(args) as c:
        obj = c.instance("eventManager.factory.instance")
        codes = args.codes.split(",")
        print("attach:", c.result("eventManager.attach", {"codes": codes}, obj), "— Ctrl+C to exit")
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
            out({"VSP_PaaS (Imou cloud)": {k: paas.get(k) for k in ("Enable", "Online", "Type", "RsServerIP")},
                 "T2UServer (P2P)": t2u, "CloudUpgrader.autoCheck": c.call("CloudUpgrader.getAutoCheck").get("params"),
                 "DeviceDiscovery": c.get_config("DeviceDiscovery")})
        elif args.action == "off":
            for name, t in (("VSP_PaaS", paas), ("T2UServer", t2u)):
                (backup_dir() / f"{name}-{datetime.now():%Y%m%d-%H%M%S}.json").write_text(json.dumps(t))
                t["Enable"] = False
                c.set_config(name, t)
            print("Cloud and P2P disabled (copies in local/backups).")


def cmd_osd(args):
    """Text overlaid on the video. The Imou logo is the 'common OSD' (VideoWidget.CommonOsdEnable):
    when it is off, the channel title (ChannelTitle.Name) shows in its corner."""
    with client(args) as c:
        vw, ct = c.get_config("VideoWidget"), c.get_config("ChannelTitle")
        if args.name is None and args.logo is None and args.time is None:
            out({"Imou logo": vw[0]["CommonOsdEnable"], "name": ct[0]["Name"],
                 "name visible": vw[0]["ChannelTitle"]["EncodeBlend"],
                 "date/time visible": vw[0]["TimeTitle"]["EncodeBlend"]})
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
                vw[0]["CommonOsdEnable"] = False  # the name takes the corner of the logo
        if args.logo is not None:
            vw[0]["CommonOsdEnable"] = args.logo == "on"
        if args.time is not None:
            vw[0]["TimeTitle"]["EncodeBlend"] = vw[0]["TimeTitle"]["PreviewBlend"] = args.time == "on"
        c.set_config("VideoWidget", vw)
        print("OK (copies in local/backups).")


def health_check(host: str, user: str, pwd: str) -> dict:
    """Checks one camera. Returns {'host', 'name', 'problems': [...], 'data': {...}}."""
    r = {"host": host, "name": "?", "problems": [], "data": {}}
    try:
        with dvrip.Client(host, user, pwd, timeout=20) as c:
            r["name"] = c.get_config("ChannelTitle")[0].get("Name") or c.result("magicBox.getSerialNo")["sn"]
            ntp, loc = c.get_config("NTP"), c.get_config("Locales")
            cam = datetime.strptime(c.result("global.getCurrentTime")["time"], "%Y-%m-%d %H:%M:%S")
            exp = datetime.strptime(dvrip.camera_local_now(ntp["TimeZone"], dvrip.dst_active(loc, ntp["TimeZone"])),
                                    "%Y-%m-%d %H:%M:%S")
            drift = (cam - exp).total_seconds()
            r["data"]["drift_s"] = int(drift)
            if abs(drift) > 120:
                r["problems"].append(f"hora desviada {int(drift)} s")
            if not ntp.get("Enable"):
                r["problems"].append("NTP disabled")
            if not loc.get("DSTEnable"):
                r["problems"].append("no daylight saving time")
            st = c.call("storage.getDeviceAllInfo")
            sd = [d for i in ((st.get("params") or {}).get("info") or []) for d in i.get("Detail", [])]
            if not sd:
                r["data"]["sd"] = "no microSD"  # informational: some models are used without a card
            for d in sd:
                pct = 100 * d["UsedBytes"] / max(1, d["TotalBytes"])
                r["data"]["sd"] = f'{d["UsedBytes"] / 1e9:.1f}/{d["TotalBytes"] / 1e9:.1f} GB ({pct:.0f} %)'
                if d.get("IsError"):
                    r["problems"].append("microSD error")
            if not c.get_config("MediaGlobal").get("OverWrite", True) and sd and pct > 90:
                r["problems"].append("SD almost full and not overwriting")
            if c.get_config("VSP_PaaS").get("Enable"):
                r["problems"].append("Imou cloud ENABLED")
            if c.get_config("T2UServer").get("Enable"):
                r["problems"].append("P2P ENABLED")
            if not c.get_config("MotionDetect")[0].get("Enable"):
                r["problems"].append("motion detection off")
            r["data"]["network"] = ", ".join(i["Name"] for i in c.result("netApp.getNetInterfaces")["netInterface"]
                                          if i.get("ConnStatus") == "Connected")
    except Exception as e:  # noqa: BLE001 — any failure is a problem to report
        r["problems"].append(f"unreachable / error: {e}")
    return r


KNOWN_FILE = Path("local/known_cameras.json")


def cmd_health(args):
    """Checks the cameras on the network and also those seen before (local/known_cameras.json):
    if a known one disappears, a warning is shown."""
    known = json.loads(KNOWN_FILE.read_text()) if KNOWN_FILE.exists() else {}
    if args.host or args.mac or args.serial:
        targets = {"?": resolve_host(args)}
    else:
        targets = {}
        for d in dhip.discover():
            if d.initialized and d.serial not in targets:
                targets[d.serial] = d.ip
        for serial, k in known.items():  # known ones that did not answer discovery
            targets.setdefault(serial, k["ip"])
        for ip in args.expect or []:
            if ip not in targets.values():
                targets[f"expected {ip}"] = ip
    pwd = password(args)
    results = []
    for serial, h in targets.items():
        r = health_check(h, args.user, pwd)
        r["serial"] = serial
        if r["name"] == "?" and serial in known:
            r["name"] = known[serial].get("name") or "?"
        results.append(r)
        if serial in known or not serial.startswith(("?", "expected")):
            if not any(p.startswith("unreachable") for p in r["problems"]):
                known[serial] = {"ip": h, "name": r["name"], "seen": f"{datetime.now():%Y-%m-%d %H:%M}"}
        time.sleep(1)  # the camera gets overloaded by bursts
    if not (args.host or args.mac or args.serial):
        KNOWN_FILE.parent.mkdir(parents=True, exist_ok=True)
        KNOWN_FILE.write_text(json.dumps(known, indent=1, ensure_ascii=False))
    if args.json:
        out(results)
    else:
        for r in results:
            estado = "OK" if not r["problems"] else "PROBLEMS: " + "; ".join(r["problems"])
            if any(p.startswith("unreachable") for p in r["problems"]) and r["serial"] in known:
                estado += f' (last seen: {known[r["serial"]]["seen"]})'
            datos = "  ".join(f"{k}={v}" for k, v in r["data"].items())
            print(f'{r["host"]:<15} {r["name"]:<15} {estado}' + (f'\n{"":<15} {datos}' if datos else ""))
    sys.exit(1 if any(r["problems"] for r in results) else 0)


def all_hosts(args) -> list[str]:
    """The given camera, or all initialized ones on the network (one IP per serial number)."""
    if args.host or args.mac or args.serial:
        return [resolve_host(args)]
    seen = {}
    for d in dhip.discover():
        if d.initialized and d.serial not in seen:
            seen[d.serial] = d.ip
    # Some cameras (e.g. IPC-A43) do not always answer discovery: add the already known ones
    # (local/known_cameras.json, maintained by `imou health`) if their port 37777 responds.
    known = json.loads(KNOWN_FILE.read_text()) if KNOWN_FILE.exists() else {}
    for serial, k in known.items():
        if serial not in seen and k.get("ip") not in seen.values():
            try:
                socket.create_connection((k["ip"], 37777), 2).close()
                seen[serial] = k["ip"]
            except OSError:
                pass
    if not seen:
        sys.exit("No initialized cameras found; use --host")
    return list(seen.values())


def _safe(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name.strip()) or "camera"


def cmd_timelapse(args):
    hosts, pwd = all_hosts(args), password(args)
    names = {}
    for h in hosts:
        with dvrip.Client(h, args.user, pwd) as c:
            names[h] = _safe(c.get_config("ChannelTitle")[0].get("Name") or c.result("magicBox.getSerialNo")["sn"])
    n = 0
    print(f"Photo every {args.every} s of: " + ", ".join(f"{names[h]} ({h})" for h in hosts) + ". Ctrl+C to stop.")
    try:
        while args.count is None or n < args.count:
            t0 = time.time()
            for h in hosts:
                d = Path(args.dir) / names[h]
                d.mkdir(parents=True, exist_ok=True)
                f = d / f"{datetime.now():%Y%m%d-%H%M%S}.jpg"
                try:
                    onvif.snapshot(h, args.user, pwd, str(f))
                except Exception as e:  # noqa: BLE001 — a failed snapshot does not stop the timelapse
                    print(f"{h}: {e}", file=sys.stderr)
            n += 1
            if args.count is None or n < args.count:
                time.sleep(max(0, args.every - (time.time() - t0)))
    except KeyboardInterrupt:
        pass
    print(f"{n} rounds saved in {args.dir}/. Video: ffmpeg -framerate 24 -pattern_type glob "
          f"-i '{args.dir}/NOMBRE/*.jpg' timelapse.mp4")


def cmd_go2rtc(args):
    """Configuration for go2rtc (live video in the browser, WebRTC). The password is not written:
    go2rtc takes it from the IMOU_PASS environment variable."""
    hosts, pwd = all_hosts(args), password(args)
    lines = ["# go2rtc.yaml generated by imoulocal. Start with: IMOU_PASS='...' go2rtc -c go2rtc.yaml",
             "# Interfaz: http://127.0.0.1:1984", "api:", '  listen: "127.0.0.1:1984"', "streams:"]
    for h in hosts:
        with dvrip.Client(h, args.user, pwd) as c:
            name = _safe(c.get_config("ChannelTitle")[0].get("Name") or h).lower()
        base = f"rtsp://{args.user}:${{IMOU_PASS}}@{h}:554/cam/realmonitor?channel=1"
        lines += [f"  {name}:", f"    - {base}&subtype=0", f"  {name}_sub:", f"    - {base}&subtype=1"]
    text = "\n".join(lines) + "\n"
    if args.output:
        Path(args.output).write_text(text)
        print(f"Saved to {args.output}")
    else:
        print(text, end="")


def cmd_frigate(args):
    """frigate.yml for Frigate (NVR with local person detection). The password is not written: Frigate takes it
    from the FRIGATE_RTSP_PASSWORD environment variable. Untested with a real Frigate."""
    hosts, pwd = all_hosts(args), password(args)
    cams = []
    for h in hosts:
        with dvrip.Client(h, args.user, pwd) as c:
            name = _safe(c.get_config("ChannelTitle")[0].get("Name") or h).lower()
            ev = c.get_config("Encode")[0]["ExtraFormat"][0]["Video"]
        cams.append((name, h, ev["Width"], ev["Height"]))
    base = "rtsp://{u}:{{FRIGATE_RTSP_PASSWORD}}@{h}:554/cam/realmonitor?channel=1&subtype={s}"
    L = ["# frigate.yml generated by imoulocal (not tested with a real Frigate; check your Frigate version).",
         "# Startup: FRIGATE_RTSP_PASSWORD='...' in the container environment.",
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
        print(f"Saved to {args.output}")
    else:
        print(text, end="")


def cmd_schedule(args):
    """Prepares automatic execution (installs nothing): user systemd units + cron lines +
    environment file for the password. Shows how to enable it."""
    out = Path(args.dir)
    out.mkdir(parents=True, exist_ok=True)
    repo = Path(__file__).resolve().parent.parent
    py = sys.executable
    envf = Path(args.env_file).expanduser()
    run = f"cd {repo} && {py} -m imoulocal.cli"
    (out / "imoulocal.env.ejemplo").write_text(
        "# Copy this file to " + str(envf) + ", set the password and protect it: chmod 600\n"
        "IMOU_PASS=PUT_THE_PASSWORD_HERE\n")
    (out / "imou-watch.service").write_text(
        "[Unit]\nDescription=imoulocal: camera watch (snapshot + log on every detection)\n"
        "After=network-online.target\n\n[Service]\n"
        f"EnvironmentFile={envf}\nWorkingDirectory={repo}\n"
        f"ExecStart={py} -m imoulocal.cli watch {Path(args.alerts).resolve()}\n"
        "Restart=always\nRestartSec=60\n\n[Install]\nWantedBy=default.target\n")
    for name, desc, cmd, when in (
            ("imou-health", "camera health check", f"health >> {Path(args.logs).resolve()}/health.log 2>&1",
             "hourly"),
            ("imou-download", "copy of the microSD recordings",
             f"download {Path(args.copies).resolve()} >> {Path(args.logs).resolve()}/download.log 2>&1",
             "*-*-* 03:00:00")):
        (out / f"{name}.service").write_text(
            f"[Unit]\nDescription=imoulocal: {desc}\n\n[Service]\nType=oneshot\nEnvironmentFile={envf}\n"
            f"WorkingDirectory={repo}\nExecStart=/bin/sh -c '{py} -m imoulocal.cli {cmd}'\n")
        (out / f"{name}.timer").write_text(
            f"[Unit]\nDescription=imoulocal: {desc} (scheduled)\n\n[Timer]\nOnCalendar={when}\n"
            "Persistent=true\n\n[Install]\nWantedBy=timers.target\n")
    (out / "crontab.txt").write_text(
        "# Alternative with cron (crontab -e). Loads the password from the environment file.\n"
        f"0 * * * * set -a; . {envf}; {run} health >> {Path(args.logs).resolve()}/health.log 2>&1\n"
        f"0 3 * * * set -a; . {envf}; {run} download {Path(args.copies).resolve()} >> "
        f"{Path(args.logs).resolve()}/download.log 2>&1\n"
        f"@reboot sleep 60; set -a; . {envf}; {run} watch {Path(args.alerts).resolve()} >> "
        f"{Path(args.logs).resolve()}/watch.log 2>&1\n")
    print(f"""Files prepared in {out}/ (nothing was installed).

To enable with user systemd:
  mkdir -p {envf.parent} {Path(args.logs).resolve()}
  cp {out}/imoulocal.env.ejemplo {envf} && chmod 600 {envf} && nano {envf}
  mkdir -p ~/.config/systemd/user && cp {out}/imou-*.service {out}/imou-*.timer ~/.config/systemd/user/
  systemctl --user daemon-reload
  systemctl --user enable --now imou-watch.service imou-health.timer imou-download.timer
  loginctl enable-linger $USER      # so it works without a logged-in session

Or with cron: see {out}/crontab.txt""")


COPY_FORBIDDEN = {"Network", "WLan", "NetWorkConfig", "AccessFilter", "ChannelTitle", "UPnP", "DVRIP",
                  "Multicast", "RTSP", "Email", "VSP_PaaS", "T2UServer"}


def cmd_copy_config(args):
    """Copies configuration sections from one camera to others (with a prior backup on each destination)."""
    pwd = password(args)
    bad = [s for s in args.sections if s in COPY_FORBIDDEN]
    if bad:
        sys.exit(f"Not copying {bad}: they belong to each camera (network, name, identity).")
    with dvrip.Client(args.source, args.user, pwd) as c:
        src = {s: c.get_config(s) for s in args.sections}
    for dst in args.to:
        with dvrip.Client(dst, args.user, pwd) as c:
            for s, table in src.items():
                old = c.get_config(s)
                (backup_dir() / f"{s}-{dst}-{datetime.now():%Y%m%d-%H%M%S}.json").write_text(json.dumps(old))
                if old == table:
                    print(f"{dst} {s}: already the same")
                    continue
                c.set_config(s, table)
                print(f"{dst} {s}: copied" + ("" if c.get_config(s) == table
                                 else " (the camera adjusted some values)"))
        time.sleep(1)


DETECTION_CODES = {"SmartMotionHuman", "SmartMotionVehicle", "VideoMotion", "AudioAnomaly", "AudioMutation",
                   "CrossLineDetection", "CrossRegionDetection"}
# Names per Dahua documentation; only VideoMotion and SmartMotionHuman have actually been seen arriving.
SYSTEM_CODES = {"StorageLowSpace", "StorageFailure", "StorageNotExist", "NetAbort", "IPConflict", "LoginFailure"}
EVENT_LABELS = {"SmartMotionHuman": "person", "VideoMotion": "motion", "AudioAnomaly": "abnormal noise",
                "AudioMutation": "sudden sound change", "StorageLowSpace": "microSD almost full",
                "StorageFailure": "microSD error", "StorageNotExist": "no microSD", "NetAbort": "network down",
                "IPConflict": "IP conflict", "LoginFailure": "failed password"}


def start_events(notification: dict | None, codes: set[str]) -> list[tuple[str, str]]:
    """From an eventManager notification, the 'Start' events whose code is in `codes` → [(time, code)]."""
    out_ = []
    for e in ((notification or {}).get("params") or {}).get("eventList", []):
        if e.get("Code") in codes and e.get("Action") == "Start":
            out_.append(((e.get("Data") or {}).get("LocaleTime", ""), e["Code"]))
    return out_


def cmd_watch(args):
    """Watches all cameras (or --host) at once. On each start event it saves a photo in
    DIR/<camera>/ and a line in DIR/events.log (camera time). Reconnects on its own if a camera drops."""
    import threading
    hosts, pwd = all_hosts(args), password(args)
    codes = set(args.codes.split(","))
    out_dir = Path(args.dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_lock = threading.Lock()

    def log(line):
        with log_lock:
            print(line, flush=True)
            with open(out_dir / "events.log", "a") as f:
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
                    log(f"{cam_now()}  {name:<14} watching ({host})")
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
                                    except Exception:  # noqa: BLE001 — e.g. IPC-A22E: no HTTP photo (404)
                                        if not shutil.which("ffmpeg"):
                                            raise
                                        subprocess.run(["ffmpeg", "-loglevel", "error", "-rtsp_transport", "tcp",
                                                        "-y", "-i", rtsp.live_url(host, args.user, pwd, subtype=1),
                                                        "-frames:v", "1", str(f)], check=True, timeout=20)
                                    foto = f"  photo {f.relative_to(out_dir)}"
                                except Exception as ex:  # noqa: BLE001
                                    foto = f"  (no photo: {ex})"
                            log(f"{when}  {name:<14} {code} ({EVENT_LABELS.get(code, '?')}){foto}")
                        if time.time() - last_ka > 30:
                            c.keepalive(); last_ka = time.time()
            except Exception as e:  # noqa: BLE001 — reconnect
                log(f"{cam_now()}  {name:<14} disconnected ({e}); retrying in 60 s")
                time.sleep(60)

    for h in hosts:
        threading.Thread(target=watch, args=(h,), daemon=True).start()
        time.sleep(1)
    print(f"Watching {len(hosts)} cameras ({', '.join(sorted(codes))}). Log in {out_dir}/events.log. "
          "Ctrl+C to exit.")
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
                sys.exit(f"Specify a direction: {', '.join(ptz.DIRECTIONS)}")
            p.move(args.arg, args.speed, args.seconds)
            print(f"Moved {args.arg} {args.seconds} s (via {p.backend})")
        elif a == "stop":
            p.stop(); print("Stopped")
        elif a == "presets":
            out(p.presets())
        elif a == "goto":
            p.goto(args.arg); print(f"Going to {args.arg}")
        elif a == "save":
            print("Saved as", p.save(args.arg, args.name or ""))
        elif a == "pos":  # imou ptz pos 177.1,0
            pan, _, tilt = (args.arg or "").partition(",")
            p.goto_position(float(pan), float(tilt or 0)); print(f"Going to pan {pan}°, tilt {tilt or 0}°")


def cmd_ftpserver(args):
    """Minimal FTP server so the cameras can upload recordings/photos to this PC (web → Settings → FTP upload)."""
    from . import ftpserver
    pwd = os.environ.get("IMOU_FTP_PASS") or getpass.getpass("FTP password for the cameras: ")
    if len(pwd) < 8:
        sys.exit("Use an FTP password of at least 8 characters (different from the cameras' password).")
    lo, _, hi = args.pasv_ports.partition("-")
    ftpserver.serve(args.dir, args.ftp_user, pwd, bind=args.bind, port=args.port, allow=args.allow,
                    pasv_ports=(int(lo), int(hi or lo)))


def cmd_smtpserver(args):
    """Local mail server: receives the cameras' alerts and saves the photos (web → Settings → Mail)."""
    from . import smtpserver
    pwd = None
    if args.smtp_user:
        pwd = os.environ.get("IMOU_SMTP_PASS") or getpass.getpass("SMTP password for the cameras: ")
    smtpserver.serve(args.dir, args.smtp_user, pwd, bind=args.bind, port=args.port, allow=args.allow)


def cmd_users(args):
    with client(args) as c:
        out(dvrip.redact({"users": c.result("userManager.getUserInfoAll")["users"],
                          "connected": c.result("userManager.getActiveUserInfoAll")["users"],
                          "recovery_contact": c.result("PasswdFind.getContact")}))


def cmd_web(args):
    from . import web
    if args.host or args.mac or args.serial:
        hosts = [resolve_host(args)]
    else:  # no camera given: all initialized ones found on the network (one IP per serial)
        seen = {}
        for d in dhip.discover():
            if d.initialized and d.serial not in seen:
                seen[d.serial] = d.ip
        hosts = list(seen.values())
        if not hosts:
            sys.exit("No initialized cameras found; use --host")
        web.serve(hosts, args.user, password(args), bind=args.bind, port=args.port, serials=seen,
                  rediscover_every=args.rediscover)
        return
    web.serve(hosts, args.user, password(args), bind=args.bind, port=args.port)


def cmd_reboot(args):
    if not args.yes:
        sys.exit("Add --yes to reboot the camera")
    with client(args) as c:
        print(c.call("magicBox.reboot"))


def cmd_methods(args):
    with client(args) as c:
        for s in args.services:
            print(f"== {s}")
            for m in c.list_methods(s):
                flag = "  ⚠ DANGEROUS" if m in DANGEROUS else ""
                print("  ", m, flag)


def cmd_call(args):
    if args.method in DANGEROUS and not args.i_know_what_im_doing:
        sys.exit(f"{args.method} can damage the camera or erase data. "
                 "Use --i-know-what-im-doing if you really want to.")
    params = json.loads(args.params) if args.params else None
    with client(args) as c:
        obj = c.instance(args.instance) if args.instance else None
        r = c.call(args.method, params, obj, timeout=args.timeout)
        out(r if args.show_secrets else dvrip.redact(r))


# --------------------------------------------------------------------------- argparse
def main(argv=None):
    p = argparse.ArgumentParser(prog="imou", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", help="camera IP")
    p.add_argument("--mac", help="camera MAC (IP is resolved by discovery)")
    p.add_argument("--serial", help="serial number (IP is resolved by discovery)")
    p.add_argument("--user", default="admin")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("discover", help="find cameras on the network (no login)")
    s.add_argument("--timeout", type=float, default=5); s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_discover)

    s = sub.add_parser("init", help="set the password of an uninitialized camera (no login)")
    s.add_argument("mac_target", metavar="MAC"); s.add_argument("--mail")
    s.set_defaults(fn=lambda a: (setattr(a, "mac", a.mac_target), cmd_init(a)))

    sub.add_parser("info", help="device summary").set_defaults(fn=cmd_info)

    s = sub.add_parser("config", help="read/write configuration (configManager)")
    s.add_argument("action", choices=["list", "get", "set", "default", "backup"])
    s.add_argument("name", nargs="?")
    s.add_argument("assign", nargs="*", help="path=value, e.g. TimeZone=1  wlan0.Enable=false")
    s.add_argument("--file", help="full JSON for set")
    s.add_argument("--show-secrets", action="store_true")
    s.set_defaults(fn=cmd_config)

    s = sub.add_parser("wifi", help="camera WiFi")
    s.add_argument("action", choices=["scan", "status", "set"]); s.add_argument("ssid", nargs="?")
    s.add_argument("--encryption", default="WPA-PSK-AES")
    s.set_defaults(fn=cmd_wifi)

    s = sub.add_parser("time", help="camera time")
    s.add_argument("action", choices=["get", "sync"])
    s.add_argument("--dst", action="store_true", help="force +1 h (usually not needed: the camera's DST rules apply)")
    s.set_defaults(fn=cmd_time)

    s = sub.add_parser("recordings", help="list microSD recordings")
    s.add_argument("--since", help="'YYYY-MM-DD HH:MM:SS' (default: 24 h ago)")
    s.add_argument("--to"); s.add_argument("--type", default="dav", choices=["dav", "jpg"])
    s.add_argument("--event", help="e.g. VideoMotion"); s.add_argument("--limit", type=int, default=200)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_recordings)

    s = sub.add_parser("url", help="RTSP URLs (live, playback, file)")
    s.add_argument("kind", choices=["live", "playback", "file"])
    s.add_argument("--subtype", type=int, default=0); s.add_argument("--start"); s.add_argument("--end")
    s.add_argument("--path"); s.add_argument("--with-password", action="store_true")
    s.add_argument("--check", action="store_true", help="check with RTSP DESCRIBE")
    s.set_defaults(fn=cmd_url)

    s = sub.add_parser("snapshot", help="save a JPEG snapshot (640x480 via ONVIF; --full = 2560x1440 via RTSP)")
    s.add_argument("output", nargs="?", default="snapshot.jpg")
    s.add_argument("--full", action="store_true", help="frame from the main stream (needs PyAV or ffmpeg)")
    s.set_defaults(fn=cmd_snapshot)

    s = sub.add_parser("onvif", help="ONVIF queries (port 80)")
    s.add_argument("action", choices=["info", "services", "profiles", "network", "time", "users", "scopes", "raw"])
    s.add_argument("--service", default="device_service", help="for raw")
    s.add_argument("--body", help="SOAP body XML, for raw"); s.add_argument("--xml", action="store_true")
    s.set_defaults(fn=cmd_onvif)

    s = sub.add_parser("record", help="save video to .ts (live, time range or SD file); no ffmpeg")
    s.add_argument("output"); s.add_argument("--seconds", type=int)
    s.add_argument("--subtype", type=int, default=0, help="0 = main (H.265), 1 = secondary (H.264)")
    s.add_argument("--no-audio", action="store_true")
    s.add_argument("--start"); s.add_argument("--end"); s.add_argument("--path")
    s.set_defaults(fn=cmd_record)

    s = sub.add_parser("events", help="watch live events (motion, etc.)")
    s.add_argument("--codes", default="All")
    s.set_defaults(fn=cmd_events)

    s = sub.add_parser("cloud", help="Imou cloud / P2P status, or disable it")
    s.add_argument("action", choices=["status", "off"])
    s.set_defaults(fn=cmd_cloud)

    s = sub.add_parser("health", help="check all cameras (time, SD, cloud, NTP…); exit code 1 if there are problems")
    s.add_argument("--json", action="store_true")
    s.add_argument("--expect", nargs="*", metavar="IP", help="IPs that must be present (warns if any is missing)")
    s.set_defaults(fn=cmd_health)

    s = sub.add_parser("download", help="copy microSD recordings (all cameras or --host) to DIR")
    s.add_argument("dir")
    s.add_argument("--since", help="'YYYY-MM-DD HH:MM:SS' camera time (default: 24 h ago)")
    s.add_argument("--to"); s.add_argument("--event", help="e.g. VideoMotion")
    s.add_argument("--limit", type=int, default=1000)
    s.set_defaults(fn=cmd_download)

    s = sub.add_parser("watch", help="watch all cameras: photo + log on each detection")
    s.add_argument("dir")
    s.add_argument("--codes", default="SmartMotionHuman,AudioAnomaly,AudioMutation," + ",".join(sorted(SYSTEM_CODES)),
                   help="events to log (comma-separated). Default: people, sound and system alerts. "
                        "Add VideoMotion for any motion")
    s.add_argument("--no-snapshot", action="store_true")
    s.set_defaults(fn=cmd_watch)

    s = sub.add_parser("ptz", help="pan/tilt/zoom and saved positions (motorized cameras)")
    s.add_argument("action", choices=["info", "status", "move", "stop", "presets", "goto", "save", "pos"])
    s.add_argument("arg", nargs="?", help="move: up/down/left/right/upleft/…/zoomin/zoomout; goto/save: preset; pos: PAN,TILT in degrees")
    s.add_argument("--speed", type=float, default=0.5, help="0..1"); s.add_argument("--seconds", type=float, default=0.5)
    s.add_argument("--name", help="save (ONVIF): preset name")
    s.add_argument("--via", choices=["auto", "dahua", "onvif"], default="auto")
    s.set_defaults(fn=cmd_ptz)

    s = sub.add_parser("ftpserver", help="local FTP server to receive camera recordings")
    s.add_argument("dir"); s.add_argument("--port", type=int, default=2121)
    s.add_argument("--bind", default="0.0.0.0"); s.add_argument("--ftp-user", default="cameras")
    s.add_argument("--pasv-ports", default="50100-50109", help="data ports (open them in the firewall)")
    s.add_argument("--allow", nargs="*", metavar="IP/RED", help="only these IPs or networks (recommended)")
    s.set_defaults(fn=cmd_ftpserver)

    s = sub.add_parser("smtpserver", help="local mail server to receive the cameras' alerts with photos")
    s.add_argument("dir"); s.add_argument("--port", type=int, default=2525)
    s.add_argument("--bind", default="0.0.0.0")
    s.add_argument("--smtp-user", help="require a user (password is prompted for or taken from IMOU_SMTP_PASS)")
    s.add_argument("--allow", nargs="*", metavar="IP/RED", help="only these IPs or networks (recommended)")
    s.set_defaults(fn=cmd_smtpserver)

    s = sub.add_parser("frigate", help="generate frigate.yml (NVR with local person detection)")
    s.add_argument("-o", "--output"); s.set_defaults(fn=cmd_frigate)

    s = sub.add_parser("schedule", help="prepare automatic watch/health/download runs (installs nothing)")
    s.add_argument("dir", nargs="?", default="local/schedule")
    s.add_argument("--env-file", default="~/.config/imoulocal/env")
    s.add_argument("--alerts", default="local/alerts"); s.add_argument("--copies", default="local/copies")
    s.add_argument("--logs", default="local/logs")
    s.set_defaults(fn=cmd_schedule)

    s = sub.add_parser("timelapse", help="periodic photo of all cameras (or --host) in DIR/<name>/")
    s.add_argument("dir"); s.add_argument("--every", type=int, default=300, help="seconds between photos")
    s.add_argument("--count", type=int, help="number of rounds (default: no limit)")
    s.set_defaults(fn=cmd_timelapse)

    s = sub.add_parser("go2rtc", help="generate go2rtc.yaml to view cameras live in the browser")
    s.add_argument("-o", "--output"); s.set_defaults(fn=cmd_go2rtc)

    s = sub.add_parser("copy-config", help="copy configuration sections from one camera to others")
    s.add_argument("sections", nargs="+", help="e.g. Locales NTP MotionDetect")
    s.add_argument("--from", dest="source", required=True, metavar="IP")
    s.add_argument("--to", nargs="+", required=True, metavar="IP")
    s.set_defaults(fn=cmd_copy_config)

    s = sub.add_parser("osd", help="video overlay text: remove the Imou logo, set name/location")
    s.add_argument("--name", help='name to show (removes the logo); "" to hide it')
    s.add_argument("--logo", choices=["on", "off"])
    s.add_argument("--time", choices=["on", "off"], help="date and time")
    s.set_defaults(fn=cmd_osd)

    sub.add_parser("users", help="users and sessions").set_defaults(fn=cmd_users)

    s = sub.add_parser("web", help="local web interface (http://127.0.0.1:8080); without --host includes all cameras")
    s.add_argument("--bind", default="127.0.0.1"); s.add_argument("--port", type=int, default=8080)
    s.add_argument("--rediscover", type=int, default=300, metavar="S",
                   help="without --host: look for new cameras every S seconds (0 = never)")
    s.set_defaults(fn=cmd_web)

    s = sub.add_parser("reboot", help="reboot the camera"); s.add_argument("--yes", action="store_true")
    s.set_defaults(fn=cmd_reboot)

    s = sub.add_parser("methods", help="list RPC methods of services (listMethod)")
    s.add_argument("services", nargs="+")
    s.set_defaults(fn=cmd_methods)

    s = sub.add_parser("call", help="raw RPC call (advanced)")
    s.add_argument("method"); s.add_argument("params", nargs="?")
    s.add_argument("--instance", help="factory method to create an object, e.g. mediaFileFind.factory.create")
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
