"""Declarative forms for the web: each field says in which section/path of the configuration it lives, its type and
which values it accepts. `render` draws the form with the current values; `apply` validates and applies what was sent.

Paths: "0.Enable", "RTP.*.Enable" ("*" = all elements of a list or keys of an object;
when reading, the first one is shown; when writing, all of them are changed).
"""
from __future__ import annotations

import html
import ipaddress
import json
import re

esc = html.escape

# ---------------------------------------------------------------- paths ----


def _walk(obj, parts):
    if not parts:
        yield obj, None
        return
    head, rest = parts[0], parts[1:]
    if head == "*":
        keys = range(len(obj)) if isinstance(obj, list) else list(obj)
    else:
        keys = [int(head) if isinstance(obj, list) else head]
    for k in keys:
        if not rest:
            yield obj, k
        else:
            yield from _walk(obj[k], rest)


def get_path(table, path):
    for parent, key in _walk(table, path.split(".")):
        return parent[key]
    raise KeyError(path)


def set_path(table, path, value):
    n = 0
    for parent, key in _walk(table, path.split(".")):
        parent[key] = value
        n += 1
    if not n:
        raise KeyError(path)


# ---------------------------------------------------------------- fields ----

class Field:
    """kind: bool | int | choice | str | password | recsched | iplist | emaillist"""

    def __init__(self, label, section, path, kind="bool", lo=0, hi=100, choices=None, help="", maxlen=64,
                 pattern=None):
        self.label, self.section, self.path, self.kind = label, section, path, kind
        self.lo, self.hi, self.choices, self.help = lo, hi, choices or [], help
        self.maxlen, self.pattern = maxlen, pattern

    # -- HTML
    def widget(self, name, value) -> str:
        k = self.kind
        if k == "bool":
            return (f'<input type="hidden" name="{name}" value="0"><input type="checkbox" name="{name}" value="1"'
                    f'{" checked" if value else ""}>')
        if k == "int":
            return f'<input type="number" name="{name}" min="{self.lo}" max="{self.hi}" value="{int(value)}" style="width:6rem">'
        if k == "choice":
            opts = list(self.choices)
            if value not in [o[0] for o in opts]:
                opts.append((value, f"{value} (current)"))
            return (f'<select name="{name}">' + "".join(
                f'<option value="{esc(json.dumps(v))}"{" selected" if v == value else ""}>{esc(str(lab))}</option>'
                for v, lab in opts) + "</select>")
        if k == "str":
            return f'<input name="{name}" value="{esc(str(value))}" maxlength="{self.maxlen}">'
        if k == "password":
            return (f'<input type="password" name="{name}" value="" placeholder="(unchanged)" '
                    f'autocomplete="new-password" maxlength="{self.maxlen}">')
        if k == "emaillist":
            return (f'<textarea name="{name}" style="height:4rem;width:22rem">{esc(chr(10).join(value))}'
                    f'</textarea>')
        if k == "iplist":
            return (f'<textarea name="{name}" style="height:6rem;width:22rem">{esc(chr(10).join(value))}'
                    f'</textarea>')
        if k == "recsched":
            return (f'<select name="{name}">' + "".join(
                f'<option value="{v}"{" selected" if v == value else ""}>{esc(lab)}</option>'
                for v, lab in RECSCHED_CHOICES if v != "custom" or value == "custom") + "</select>")
        raise ValueError(k)

    # -- read / write
    def read(self, tables):
        t = tables[self.section]
        if self.kind == "recsched":
            return recsched_read(t)
        if self.kind in ("iplist", "emaillist"):
            return list(get_path(t, self.path))
        return get_path(t, self.path)

    def parse(self, raw: str):
        k = self.kind
        if k == "bool":
            return raw == "1"
        if k == "int":
            v = int(raw)
            if not self.lo <= v <= self.hi:
                raise ValueError(f"{self.label}: out of range {self.lo}-{self.hi}")
            return v
        if k == "choice":
            v = json.loads(raw)
            if v not in [o[0] for o in self.choices]:
                raise ValueError(f"{self.label}: invalid value")
            return v
        if k in ("str", "password"):
            if len(raw) > self.maxlen or (self.pattern and raw and not re.fullmatch(self.pattern, raw)):
                raise ValueError(f"{self.label}: invalid value")
            return raw
        if k == "iplist":
            ips = [x.strip() for x in re.split(r"[\s,;]+", raw) if x.strip()]
            for ip in ips:
                ipaddress.ip_network(ip, strict=False)  # accepts an IP or a network; raises ValueError if invalid
            return ips
        if k == "emaillist":
            mails = [x.strip() for x in re.split(r"[\s,;]+", raw) if x.strip()]
            for m in mails:
                if not re.fullmatch(r"[^@\s]+@[^@\s]+", m) or len(m) > 64:
                    raise ValueError(f"{self.label}: invalid address: {m}")
            if len(mails) > 5:
                raise ValueError(f"{self.label}: at most 5")
            return mails
        if k == "recsched":
            if raw not in [v for v, _ in RECSCHED_CHOICES]:
                raise ValueError(f"{self.label}: invalid value")
            return raw
        raise ValueError(k)

    def write(self, tables, value):
        t = tables[self.section]
        if self.kind == "password":
            if value:
                set_path(t, self.path, value)
        elif self.kind == "recsched":
            recsched_write(t, value)
        elif self.kind == "iplist":
            set_path(t, self.path, value)
            parent_path = self.path.rsplit(".", 1)
            enable_path = (parent_path[0] + "." if len(parent_path) > 1 else "") + "TrustEnable"
            set_path(t, enable_path, [True] * len(value))
        else:
            set_path(t, self.path, value)


# ------------------------------------------------- recording schedule ----
# Record[0].TimeSection: 8 days (Sunday..Saturday + holidays) × 6 slots "MASK HH:MM:SS-HH:MM:SS".
# Mask: bit 0 continuous, bit 1 detection, bit 2 alarm; the same +16 for the secondary stream.

RECSCHED_CHOICES = [("motion", "Only on motion detection (movement/alarm)"),
                    ("continuous", "Continuous all day (+ detection marks)"),
                    ("custom", "Custom schedule (left untouched)")]
_MASK = {"motion": 0x6 | 0x6 << 16, "continuous": 0x7 | 0x7 << 16}


def recsched_read(table) -> str:
    ts = table[0]["TimeSection"]
    first = [d[0] for d in ts]
    rest_zero = all(s.split()[0] == "0" for d in ts for s in d[1:])
    if rest_zero and all(f.endswith(" 00:00:00-23:59:59") or f.endswith(" 00:00:00-24:00:00") for f in first):
        masks = {int(f.split()[0]) for f in first}
        if len(masks) == 1:
            m = masks.pop()
            for name, val in _MASK.items():
                if m == val:
                    return name
    return "custom"


def recsched_write(table, value):
    if value == "custom":
        return
    m = _MASK[value]
    ts = table[0]["TimeSection"]
    for i in range(len(ts)):
        ts[i] = [f"{m} 00:00:00-23:59:59"] + ["0 00:00:00-23:59:59"] * (len(ts[i]) - 1)


# ----------------------------------------------------------------- pages ----

DAYS = [(-1, "Never"), (7, "Every day"), (0, "Sunday"), (1, "Monday"), (2, "Tuesday"), (3, "Wednesday"),
        (4, "Thursday"), (5, "Friday"), (6, "Saturday")]

FORMS = {
    "recording": {
        "title": "Recording",
        "groups": [
            ("What and when to record", [
                Field("Recording", "RecordMode", "0.Mode", "choice",
                      choices=[(0, "By schedule (normal)"), (1, "Always (manual)"), (2, "Disabled")]),
                Field("Schedule", "Record", "", "recsched",
                      help="Same for all 7 days and holidays. 'Continuous' fills the microSD faster."),
                Field("Record on motion detection", "MotionDetect", "0.EventHandler.RecordEnable"),
                Field("Recording seconds after motion", "MotionDetect", "0.EventHandler.RecordLatch",
                      "int", lo=10, hi=300),
                Field("Pre-recording seconds", "Record", "0.PreRecord", "int", lo=0, hi=10),
                Field("Overwrite the oldest when the SD card is full", "MediaGlobal", "OverWrite"),
            ], ""),
            ("Space saving", [
                Field("Smart encoding (H.265+ / Smart Codec)", "SmartEncode", "0.Enable",
                      help="Greatly reduces size in still scenes. Incompatible with changing the GOP, ROI, SVC and "
                           "90° rotation."),
            ], ""),
        ],
    },
    "audio": {
        "title": "Sound",
        "groups": [
            ("Sound detection", [
                Field("Sound detection enabled", "AudioDetect", "0.Enable"),
                Field("Abnormal noise (unusual sounds)", "AudioDetect", "0.AnomalyDetect"),
                Field("Abnormal noise sensitivity", "AudioDetect", "0.AnomalySensitive", "int", lo=1, hi=100),
                Field("Sudden volume change (bangs, shouts)", "AudioDetect", "0.MutationDetect"),
                Field("Sudden change threshold", "AudioDetect", "0.MutationThreold", "int", lo=1, hi=100),
            ], "Generates events that <code>imou watch</code> logs (AudioAnomaly / AudioMutation)."),
            ("Volume", [
                Field("Microphone", "AudioInputVolume", "0", "int", lo=0, hi=100),
                Field("Speaker", "AudioOutputVolume", "0", "int", lo=0, hi=100),
                Field("Audio in recording (main stream)", "Encode", "0.MainFormat.*.AudioEnable"),
            ], ""),
        ],
    },
    "maintenance": {
        "title": "Maintenance and alerts",
        "groups": [
            ("Automatic reboot", [
                Field("Reboot automatically", "AutoMaintain", "AutoRebootEnable"),
                Field("Day", "AutoMaintain", "AutoRebootDay", "choice", choices=DAYS),
                Field("Hour", "AutoMaintain", "AutoRebootHour", "int", lo=0, hi=23),
                Field("Minute", "AutoMaintain", "AutoRebootMinute", "int", lo=0, hi=59),
            ], "The time is the camera's time. With local NTP, the time is restored after the reboot."),
            ("Alerts (events for <code>imou watch</code>)", [
                Field("microSD almost full", "StorageLowSpace", "Enable"),
                Field("Free space threshold (%)", "StorageLowSpace", "LowerLimit", "int", lo=1, hi=99),
                Field("microSD error", "StorageFailure", "Enable"),
                Field("No microSD", "StorageNotExist", "Enable"),
                Field("Network disconnected", "NetAbort", "Enable"),
                Field("IP conflict", "IPConflict", "Enable"),
                Field("Failed password attempts", "LoginFailureAlarm", "Enable"),
            ], ""),
        ],
    },
    "upload": {  # note: the IPC-F42 firmware rejects setConfig NAS
        "title": "FTP upload",
        "groups": [
            ("FTP server", [
                Field("Upload to FTP", "NAS", "0.Enable"),
                Field("Server (IP)", "NAS", "0.Address", "str", maxlen=64, pattern=r"[0-9A-Za-z.\-:]+"),
                Field("Port", "NAS", "0.Port", "int", lo=1, hi=65535),
                Field("User", "NAS", "0.UserName", "str", maxlen=32),
                Field("Password", "NAS", "0.Password", "password", maxlen=32),
                Field("Folder", "NAS", "0.Directory", "str", maxlen=64, pattern=r"[0-9A-Za-z_\-/.]*"),
            ], "<b>The IPC-F42 rejects saving this section</b> (Imou firmware). On other models: "
               "<code>imou ftpserver DIR --port 2121</code>."),
            ("What gets uploaded", [
                Field("Detection videos", "RecordStoragePoint", "0.VideoDetectRecord.FTP"),
                Field("Detection photos", "RecordStoragePoint", "0.VideoDetectSnapShot.FTP"),
                Field("Alarm videos", "RecordStoragePoint", "0.AlarmRecord.FTP"),
                Field("Scheduled/continuous videos", "RecordStoragePoint", "0.TimingRecord.FTP"),
            ], "The local copy on the microSD is kept."),
        ],
    },
    "security": {
        "title": "Security",
        "groups": [
            ("Allowed IP list", [
                Field("Enable (only these IPs can connect)", "AccessFilter", "Enable"),
                Field("Allowed IPs or networks (one per line)", "AccessFilter", "TrustList", "iplist"),
            ], "<b>Caution:</b> if this PC is not on the list, you will lose access. The web refuses to enable it "
               "if it does not include the IP from which this PC reaches the camera."),
            ("Network services", [
                Field("RTSP multicast (main and secondary streams)", "Multicast", "RTP.*.Enable"),
                Field("Telnet (should be disabled)", "Telnet", "Enable"),
            ], ""),
        ],
    },
}


PROFILE = "0"  # active image profile (VideoInMode Config[0]); the tested cameras use 0

FORMS["image_adv"] = {
    "title": "Advanced image",
    "groups": [
        ("Exposure", [
            Field("Exposure compensation", "VideoInExposure", f"0.{PROFILE}.Compensation", "int", lo=0, hi=100),
            Field("Anti-flicker", "VideoInExposure", f"0.{PROFILE}.AntiFlicker", "choice",
                  choices=[(0, "Outdoor (no artificial light)"), (1, "50 Hz (Europe)"), (2, "60 Hz")]),
            Field("Maximum gain", "VideoInExposure", f"0.{PROFILE}.GainMax", "int", lo=0, hi=100,
                  help="More gain = brighter at night but more noise."),
            Field("Automatic maximum gain", "VideoInExposure", f"0.{PROFILE}.AutoGainMax", "int", lo=0, hi=10),
        ], "Dahua API values; anti-flicker 1 = 50 Hz is the norm with artificial light in Europe."),
        ("White balance", [
            Field("Mode", "VideoInWhiteBalance", f"0.{PROFILE}.Mode", "choice",
                  choices=[("Auto", "Automatic"), ("Natural", "Natural light"), ("StreetLamp", "Street lamp"),
                           ("Outdoor", "Outdoor"), ("Manual", "Manual (gains below)")]),
            Field("Red gain (manual)", "VideoInWhiteBalance", f"0.{PROFILE}.GainRed", "int", lo=0, hi=100),
            Field("Green gain (manual)", "VideoInWhiteBalance", f"0.{PROFILE}.GainGreen", "int", lo=0, hi=100),
            Field("Blue gain (manual)", "VideoInWhiteBalance", f"0.{PROFILE}.GainBlue", "int", lo=0, hi=100),
        ], ""),
        ("Noise reduction", [
            Field("2D enabled", "VideoInDenoise", f"0.{PROFILE}.2DEnable"),
            Field("2D level", "VideoInDenoise", f"0.{PROFILE}.2DLevel", "int", lo=0, hi=100),
            Field("3D level (automatic)", "VideoInDenoise", f"0.{PROFILE}.3DAutoType.AutoLevel", "int", lo=0, hi=100,
                  help="More reduction = cleaner image at night but more ghosting on moving objects."),
        ], ""),
    ],
}

FORMS["email"] = {
    "title": "Email",
    "groups": [
        ("Mail server (SMTP)", [
            Field("Email enabled", "Email", "Enable"),
            Field("Server (IP or name)", "Email", "Address", "str", maxlen=64, pattern=r"[0-9A-Za-z.\-]+"),
            Field("Port", "Email", "Port", "int", lo=1, hi=65535),
            Field("Requires user", "Email", "Authentication"),
            Field("User", "Email", "UserName", "str", maxlen=64),
            Field("Password", "Email", "Password", "password", maxlen=64),
            Field("STARTTLS", "Email", "TlsEnable", help="Disable it for the local imoulocal server."),
            Field("SSL", "Email", "SslEnable"),
        ], "<b>On the IPC-F42 it never managed to send emails</b> (tested with real detections). "
           "For alerts use <code>imou watch</code>."),
        ("Message", [
            Field("Sender", "Email", "SendAddress", "str", maxlen=64),
            Field("Recipients (one per line)", "Email", "Receivers", "emaillist"),
            Field("Subject", "Email", "Title", "str", maxlen=64),
            Field("Attach photo", "Email", "AttachEnable"),
            Field("Minimum interval between emails (s)", "Email", "SendInterv", "int", lo=0, hi=3600),
        ], ""),
        ("When to send", [
            Field("On motion detection", "MotionDetect", "0.EventHandler.MailEnable"),
            Field("When the microSD is almost full", "StorageLowSpace", "EventHandler.MailEnable"),
            Field("On microSD error", "StorageFailure", "EventHandler.MailEnable"),
            Field("On failed password attempts", "LoginFailureAlarm", "EventHandler.MailEnable"),
        ], ""),
    ],
}

FORMS["deterrence"] = {
    "title": "Light and siren",
    "groups": [
        ("On motion detection", [
            Field("Turn on/flash the light", "MotionDetect", "0.EventHandler.LightingLink.Enable"),
            Field("Light type", "MotionDetect", "0.EventHandler.LightingLink.FilckerLightType", "choice",
                  choices=[("WhiteLight", "White light"), ("InfraredLight", "Infrared")]),
            Field("Number of flashes", "MotionDetect", "0.EventHandler.LightingLink.FilckerTimes", "int", lo=0, hi=60),
            Field("Flash interval", "MotionDetect", "0.EventHandler.LightingLink.FilckerIntevalTime", "int",
                  lo=1, hi=60),
            Field("Siren / alarm audio", "MotionDetect", "0.EventHandler.VoiceEnable"),
        ], ""),
        ("On person detection (smart detection)", [
            Field("Turn on the light", "SmartMotionDetect", "0.EventHandler.LightingLink.Enable"),
            Field("Siren / alarm audio", "SmartMotionDetect", "0.EventHandler.VoiceEnable"),
        ], "All firmware declares light and siren even if the camera lacks that hardware: it only has an effect "
           "on models with a floodlight/speaker. <b>Untested</b> on a camera with a floodlight."),
    ],
}

FORMS["security"]["groups"].append(
    ("Encrypted video", [
        Field("Encrypt video (AES)", "EncodeEncrypt", "0.0.EncryptEnable",
              help="With this enabled, VLC, go2rtc, Frigate and imoulocal recording will no longer be able to "
                   "view the video."),
    ], "<b>Not recommended</b> unless you use a player that supports Dahua encryption."))


def fields(form) -> list[Field]:
    return [f for _, fs, _ in form["groups"] for f in fs]


def load(c, form) -> dict:
    """Reads the form's sections. Those the camera does not have are skipped: their fields are shown as
    'not available' and are not written."""
    out = {}
    for s in dict.fromkeys(f.section for f in fields(form)):
        try:
            out[s] = c.get_config(s)
        except Exception:  # noqa: BLE001 — section does not exist on this model/firmware
            pass
    return out


def render(form, tables, action) -> str:
    out = [f'<form method="post" action="{esc(action)}">']
    i = 0
    for title, fs, note in form["groups"]:
        rows = ""
        for f in fs:
            try:
                val = f.read(tables)
                w = f.widget(f"f{i}", val)
            except (KeyError, IndexError, TypeError):
                w = '<i style="color:#888">not available on this camera</i>'
            hlp = f'<br><small style="color:#666">{esc(f.help)}</small>' if f.help else ""
            rows += f"<tr><td>{esc(f.label)}{hlp}</td><td>{w}</td></tr>"
            i += 1
        out.append(f'<div class="card"><h3>{title}</h3><table>{rows}</table>'
                   + (f'<p style="color:#666;font-size:.88rem">{note}</p>' if note else "") + "</div>")
    out.append('<p><button>Save</button> (copy of each section in local/backups; it is re-read and a warning is '
               "shown if the camera adjusts anything)</p></form>")
    return "".join(out)


def apply(form, tables, data: dict) -> dict:
    """Applies the submitted values to copies of `tables`. Returns the new tables."""
    new = json.loads(json.dumps(tables))
    for i, f in enumerate(fields(form)):
        key = f"f{i}"
        if key not in data:
            continue
        try:
            f.read(tables)
        except (KeyError, IndexError, TypeError):
            continue  # field not available on this camera
        f.write(new, f.parse(data[key]))
    return new
