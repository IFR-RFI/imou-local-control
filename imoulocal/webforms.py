"""Formularios declarativos para la web: cada campo dice en qué sección/ruta de configuración vive, su tipo y
qué valores admite. `render` dibuja el formulario con los valores actuales; `apply` valida y aplica lo enviado.

Rutas: "0.Enable", "RTP.*.Enable" ("*" = todos los elementos de una lista o claves de un objeto;
al leer se muestra el primero, al escribir se cambian todos).
"""
from __future__ import annotations

import html
import ipaddress
import json
import re

esc = html.escape

# ---------------------------------------------------------------- rutas ----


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


# ---------------------------------------------------------------- campos ----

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
                opts.append((value, f"{value} (actual)"))
            return (f'<select name="{name}">' + "".join(
                f'<option value="{esc(json.dumps(v))}"{" selected" if v == value else ""}>{esc(str(lab))}</option>'
                for v, lab in opts) + "</select>")
        if k == "str":
            return f'<input name="{name}" value="{esc(str(value))}" maxlength="{self.maxlen}">'
        if k == "password":
            return (f'<input type="password" name="{name}" value="" placeholder="(sin cambiar)" '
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

    # -- lectura / escritura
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
                raise ValueError(f"{self.label}: fuera de {self.lo}-{self.hi}")
            return v
        if k == "choice":
            v = json.loads(raw)
            if v not in [o[0] for o in self.choices]:
                raise ValueError(f"{self.label}: valor no válido")
            return v
        if k in ("str", "password"):
            if len(raw) > self.maxlen or (self.pattern and raw and not re.fullmatch(self.pattern, raw)):
                raise ValueError(f"{self.label}: valor no válido")
            return raw
        if k == "iplist":
            ips = [x.strip() for x in re.split(r"[\s,;]+", raw) if x.strip()]
            for ip in ips:
                ipaddress.ip_network(ip, strict=False)  # admite IP o red; lanza ValueError si no vale
            return ips
        if k == "emaillist":
            mails = [x.strip() for x in re.split(r"[\s,;]+", raw) if x.strip()]
            for m in mails:
                if not re.fullmatch(r"[^@\s]+@[^@\s]+", m) or len(m) > 64:
                    raise ValueError(f"{self.label}: dirección no válida: {m}")
            if len(mails) > 5:
                raise ValueError(f"{self.label}: como mucho 5")
            return mails
        if k == "recsched":
            if raw not in [v for v, _ in RECSCHED_CHOICES]:
                raise ValueError(f"{self.label}: valor no válido")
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


# ------------------------------------------------- horario de grabación ----
# Record[0].TimeSection: 8 días (domingo..sábado + festivos) × 6 franjas "MÁSCARA HH:MM:SS-HH:MM:SS".
# Máscara: bit 0 continua, bit 1 detección, bit 2 alarma; los mismos +16 para el flujo secundario.

RECSCHED_CHOICES = [("motion", "Solo al detectar (movimiento/alarma)"),
                    ("continuous", "Continua todo el día (+ marcas de detección)"),
                    ("custom", "Horario personalizado (no se toca)")]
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


# --------------------------------------------------------------- páginas ----

DAYS = [(-1, "Nunca"), (7, "Todos los días"), (0, "Domingo"), (1, "Lunes"), (2, "Martes"), (3, "Miércoles"),
        (4, "Jueves"), (5, "Viernes"), (6, "Sábado")]

FORMS = {
    "recording": {
        "title": "Grabación",
        "groups": [
            ("Qué y cuándo graba", [
                Field("Grabación", "RecordMode", "0.Mode", "choice",
                      choices=[(0, "Según horario (normal)"), (1, "Siempre (manual)"), (2, "Desactivada")]),
                Field("Horario", "Record", "", "recsched",
                      help="Igual para los 7 días y festivos. 'Continua' llena antes la microSD."),
                Field("Grabar al detectar movimiento", "MotionDetect", "0.EventHandler.RecordEnable"),
                Field("Segundos de grabación tras el movimiento", "MotionDetect", "0.EventHandler.RecordLatch",
                      "int", lo=10, hi=300),
                Field("Segundos de pregrabación", "Record", "0.PreRecord", "int", lo=0, hi=10),
                Field("Sobrescribir lo más antiguo cuando se llena la SD", "MediaGlobal", "OverWrite"),
            ], ""),
            ("Ahorro de espacio", [
                Field("Codificación inteligente (H.265+ / Smart Codec)", "SmartEncode", "0.Enable",
                      help="Reduce mucho el tamaño en escenas quietas. Incompatible con cambiar el GOP, ROI, SVC y "
                           "rotación 90°."),
            ], ""),
        ],
    },
    "audio": {
        "title": "Sonido",
        "groups": [
            ("Detección de sonido", [
                Field("Detección de sonido activada", "AudioDetect", "0.Enable"),
                Field("Ruido anómalo (sonidos fuera de lo normal)", "AudioDetect", "0.AnomalyDetect"),
                Field("Sensibilidad ruido anómalo", "AudioDetect", "0.AnomalySensitive", "int", lo=1, hi=100),
                Field("Cambio brusco de volumen (golpes, gritos)", "AudioDetect", "0.MutationDetect"),
                Field("Umbral de cambio brusco", "AudioDetect", "0.MutationThreold", "int", lo=1, hi=100),
            ], "Genera eventos que <code>imou watch</code> registra (AudioAnomaly / AudioMutation)."),
            ("Volumen", [
                Field("Micrófono", "AudioInputVolume", "0", "int", lo=0, hi=100),
                Field("Altavoz", "AudioOutputVolume", "0", "int", lo=0, hi=100),
                Field("Audio en la grabación (flujo principal)", "Encode", "0.MainFormat.*.AudioEnable"),
            ], ""),
        ],
    },
    "maintenance": {
        "title": "Mantenimiento y avisos",
        "groups": [
            ("Reinicio automático", [
                Field("Reiniciar automáticamente", "AutoMaintain", "AutoRebootEnable"),
                Field("Día", "AutoMaintain", "AutoRebootDay", "choice", choices=DAYS),
                Field("Hora", "AutoMaintain", "AutoRebootHour", "int", lo=0, hi=23),
                Field("Minuto", "AutoMaintain", "AutoRebootMinute", "int", lo=0, hi=59),
            ], "La hora es la de la cámara. Con NTP local la hora se recupera tras el reinicio."),
            ("Avisos (eventos para <code>imou watch</code>)", [
                Field("microSD casi llena", "StorageLowSpace", "Enable"),
                Field("Umbral de espacio libre (%)", "StorageLowSpace", "LowerLimit", "int", lo=1, hi=99),
                Field("Error de la microSD", "StorageFailure", "Enable"),
                Field("Sin microSD", "StorageNotExist", "Enable"),
                Field("Red desconectada", "NetAbort", "Enable"),
                Field("Conflicto de IP", "IPConflict", "Enable"),
                Field("Intentos de contraseña fallidos", "LoginFailureAlarm", "Enable"),
            ], ""),
        ],
    },
    "upload": {  # aviso: el firmware IPC-F42 rechaza setConfig NAS
        "title": "Subida FTP",
        "groups": [
            ("Servidor FTP", [
                Field("Subir a FTP", "NAS", "0.Enable"),
                Field("Servidor (IP)", "NAS", "0.Address", "str", maxlen=64, pattern=r"[0-9A-Za-z.\-:]+"),
                Field("Puerto", "NAS", "0.Port", "int", lo=1, hi=65535),
                Field("Usuario", "NAS", "0.UserName", "str", maxlen=32),
                Field("Contraseña", "NAS", "0.Password", "password", maxlen=32),
                Field("Carpeta", "NAS", "0.Directory", "str", maxlen=64, pattern=r"[0-9A-Za-z_\-/.]*"),
            ], "<b>El IPC-F42 rechaza guardar esta sección</b> (firmware Imou). En otros modelos: <code>imou ftpserver DIR --port 2121</code>."),
            ("Qué se sube", [
                Field("Vídeos de detección", "RecordStoragePoint", "0.VideoDetectRecord.FTP"),
                Field("Fotos de detección", "RecordStoragePoint", "0.VideoDetectSnapShot.FTP"),
                Field("Vídeos de alarma", "RecordStoragePoint", "0.AlarmRecord.FTP"),
                Field("Vídeos programados/continuos", "RecordStoragePoint", "0.TimingRecord.FTP"),
            ], "La copia local en la microSD se mantiene."),
        ],
    },
    "security": {
        "title": "Seguridad",
        "groups": [
            ("Lista de IPs permitidas", [
                Field("Activar (solo podrán conectar estas IPs)", "AccessFilter", "Enable"),
                Field("IPs o redes permitidas (una por línea)", "AccessFilter", "TrustList", "iplist"),
            ], "<b>Cuidado:</b> si este PC no está en la lista, perderás el acceso. La web se niega a activarla "
               "si no incluye la IP desde la que este PC llega a la cámara."),
            ("Servicios de red", [
                Field("Multicast RTSP (flujo principal y secundario)", "Multicast", "RTP.*.Enable"),
                Field("Telnet (debe estar desactivado)", "Telnet", "Enable"),
            ], ""),
        ],
    },
}


PROFILE = "0"  # perfil de imagen activo (VideoInMode Config[0]); las cámaras probadas usan el 0

FORMS["image_adv"] = {
    "title": "Imagen avanzada",
    "groups": [
        ("Exposición", [
            Field("Compensación de exposición", "VideoInExposure", f"0.{PROFILE}.Compensation", "int", lo=0, hi=100),
            Field("Antiparpadeo", "VideoInExposure", f"0.{PROFILE}.AntiFlicker", "choice",
                  choices=[(0, "Exterior (sin luz artificial)"), (1, "50 Hz (España)"), (2, "60 Hz")]),
            Field("Ganancia máxima", "VideoInExposure", f"0.{PROFILE}.GainMax", "int", lo=0, hi=100,
                  help="Más ganancia = más luminosidad de noche pero más ruido."),
            Field("Ganancia máxima automática", "VideoInExposure", f"0.{PROFILE}.AutoGainMax", "int", lo=0, hi=10),
        ], "Valores de la API Dahua; antiparpadeo 1 = 50 Hz es lo normal con luz artificial en Europa."),
        ("Balance de blancos", [
            Field("Modo", "VideoInWhiteBalance", f"0.{PROFILE}.Mode", "choice",
                  choices=[("Auto", "Automático"), ("Natural", "Luz natural"), ("StreetLamp", "Farolas"),
                           ("Outdoor", "Exterior"), ("Manual", "Manual (ganancias abajo)")]),
            Field("Ganancia rojo (manual)", "VideoInWhiteBalance", f"0.{PROFILE}.GainRed", "int", lo=0, hi=100),
            Field("Ganancia verde (manual)", "VideoInWhiteBalance", f"0.{PROFILE}.GainGreen", "int", lo=0, hi=100),
            Field("Ganancia azul (manual)", "VideoInWhiteBalance", f"0.{PROFILE}.GainBlue", "int", lo=0, hi=100),
        ], ""),
        ("Reducción de ruido", [
            Field("2D activada", "VideoInDenoise", f"0.{PROFILE}.2DEnable"),
            Field("Nivel 2D", "VideoInDenoise", f"0.{PROFILE}.2DLevel", "int", lo=0, hi=100),
            Field("Nivel 3D (automático)", "VideoInDenoise", f"0.{PROFILE}.3DAutoType.AutoLevel", "int", lo=0, hi=100,
                  help="Más reducción = imagen más limpia de noche pero más estela en lo que se mueve."),
        ], ""),
    ],
}

FORMS["email"] = {
    "title": "Correo",
    "groups": [
        ("Servidor de correo (SMTP)", [
            Field("Correo activado", "Email", "Enable"),
            Field("Servidor (IP o nombre)", "Email", "Address", "str", maxlen=64, pattern=r"[0-9A-Za-z.\-]+"),
            Field("Puerto", "Email", "Port", "int", lo=1, hi=65535),
            Field("Requiere usuario", "Email", "Authentication"),
            Field("Usuario", "Email", "UserName", "str", maxlen=64),
            Field("Contraseña", "Email", "Password", "password", maxlen=64),
            Field("STARTTLS", "Email", "TlsEnable", help="Desactívalo para el servidor local de imoulocal."),
            Field("SSL", "Email", "SslEnable"),
        ], "<b>En el IPC-F42 no llegó a enviar correos</b> (probado con detecciones reales). Para avisos usa <code>imou watch</code>."),
        ("Mensaje", [
            Field("Remitente", "Email", "SendAddress", "str", maxlen=64),
            Field("Destinatarios (uno por línea)", "Email", "Receivers", "emaillist"),
            Field("Asunto", "Email", "Title", "str", maxlen=64),
            Field("Adjuntar foto", "Email", "AttachEnable"),
            Field("Intervalo mínimo entre correos (s)", "Email", "SendInterv", "int", lo=0, hi=3600),
        ], ""),
        ("Cuándo enviar", [
            Field("Al detectar movimiento", "MotionDetect", "0.EventHandler.MailEnable"),
            Field("Con la microSD casi llena", "StorageLowSpace", "EventHandler.MailEnable"),
            Field("Con error de microSD", "StorageFailure", "EventHandler.MailEnable"),
            Field("Con intentos de contraseña fallidos", "LoginFailureAlarm", "EventHandler.MailEnable"),
        ], ""),
    ],
}

FORMS["deterrence"] = {
    "title": "Luz y sirena",
    "groups": [
        ("Al detectar movimiento", [
            Field("Encender/parpadear la luz", "MotionDetect", "0.EventHandler.LightingLink.Enable"),
            Field("Tipo de luz", "MotionDetect", "0.EventHandler.LightingLink.FilckerLightType", "choice",
                  choices=[("WhiteLight", "Luz blanca"), ("InfraredLight", "Infrarrojos")]),
            Field("Número de parpadeos", "MotionDetect", "0.EventHandler.LightingLink.FilckerTimes", "int", lo=0, hi=60),
            Field("Intervalo de parpadeo", "MotionDetect", "0.EventHandler.LightingLink.FilckerIntevalTime", "int",
                  lo=1, hi=60),
            Field("Sirena / audio de alarma", "MotionDetect", "0.EventHandler.VoiceEnable"),
        ], ""),
        ("Al detectar una persona (detección inteligente)", [
            Field("Encender la luz", "SmartMotionDetect", "0.EventHandler.LightingLink.Enable"),
            Field("Sirena / audio de alarma", "SmartMotionDetect", "0.EventHandler.VoiceEnable"),
        ], "El firmware de todas declara luz y sirena aunque la cámara no tenga ese hardware: solo surte efecto "
           "en modelos con foco/altavoz. <b>Sin probar</b> en una cámara con foco."),
    ],
}

FORMS["security"]["groups"].append(
    ("Vídeo cifrado", [
        Field("Cifrar el vídeo (AES)", "EncodeEncrypt", "0.0.EncryptEnable",
              help="Con esto activado, VLC, go2rtc, Frigate y la grabación de imoulocal dejarán de ver el vídeo."),
    ], "<b>No recomendado</b> salvo que uses un reproductor que admita el cifrado de Dahua."))


def fields(form) -> list[Field]:
    return [f for _, fs, _ in form["groups"] for f in fs]


def load(c, form) -> dict:
    """Lee las secciones del formulario. Las que la cámara no tiene se omiten: sus campos se muestran como
    'no disponible' y no se escriben."""
    out = {}
    for s in dict.fromkeys(f.section for f in fields(form)):
        try:
            out[s] = c.get_config(s)
        except Exception:  # noqa: BLE001 — sección inexistente en este modelo/firmware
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
                w = '<i style="color:#888">no disponible en esta cámara</i>'
            hlp = f'<br><small style="color:#666">{esc(f.help)}</small>' if f.help else ""
            rows += f"<tr><td>{esc(f.label)}{hlp}</td><td>{w}</td></tr>"
            i += 1
        out.append(f'<div class="card"><h3>{title}</h3><table>{rows}</table>'
                   + (f'<p style="color:#666;font-size:.88rem">{note}</p>' if note else "") + "</div>")
    out.append('<p><button>Guardar</button> (copia de cada sección en local/backups; se relee y se avisa si la '
               "cámara ajusta algo)</p></form>")
    return "".join(out)


def apply(form, tables, data: dict) -> dict:
    """Aplica los valores enviados sobre copias de `tables`. Devuelve las tablas nuevas."""
    new = json.loads(json.dumps(tables))
    for i, f in enumerate(fields(form)):
        key = f"f{i}"
        if key not in data:
            continue
        try:
            f.read(tables)
        except (KeyError, IndexError, TypeError):
            continue  # campo no disponible en esta cámara
        f.write(new, f.parse(data[key]))
    return new
