"""Grabación RTSP en Python puro, sin ffmpeg: RTSP/TCP + RTP → MPEG-TS (vídeo + audio).

Las cámaras Imou envían H.265 (principal) o H.264 (secundario) y audio AAC (MPEG4-GENERIC, AAC-hbr).
El resultado es un .ts estándar que abren VLC, mpv, navegadores con hls.js, ffmpeg, etc.

Uso:
    with Session(url, user, password) as s:
        s.record("clip.ts", seconds=30)
"""
from __future__ import annotations

import base64
import hashlib
import re
import socket
import struct
import time
from dataclasses import dataclass, field


# ---------------------------------------------------------------- RTSP ----

@dataclass
class Track:
    kind: str                 # "video" | "audio"
    codec: str                # "H264" | "H265" | "MPEG4-GENERIC" | ...
    clock: int
    control: str
    fmtp: dict = field(default_factory=dict)
    channel: int = -1         # canal interleaved RTP
    rtptime0: int | None = None


def parse_sdp(sdp: str) -> list[Track]:
    tracks: list[Track] = []
    cur: Track | None = None
    for line in sdp.splitlines():
        line = line.strip()
        if line.startswith("m="):
            cur = Track(kind=line[2:].split()[0], codec="", clock=90000, control="")
            tracks.append(cur)
        elif cur is None:
            continue
        elif line.startswith("a=rtpmap:"):
            enc = line.split(None, 1)[1].split("/")
            cur.codec, cur.clock = enc[0].upper(), int(enc[1])
        elif line.startswith("a=control:"):
            cur.control = line[len("a=control:"):]
        elif line.startswith("a=fmtp:"):
            for kv in line.split(None, 1)[1].split(";"):
                if "=" in kv:
                    k, v = kv.strip().split("=", 1)
                    cur.fmtp[k.lower()] = v
    return [t for t in tracks if t.codec]


class RTSPError(RuntimeError):
    pass


class Session:
    def __init__(self, url: str, user: str, password: str, timeout: float = 15):
        m = re.match(r"rtsp://(?:[^@/]*@)?([^/:]+)(?::(\d+))?(/.*)", url)
        if not m:
            raise ValueError(f"URL RTSP no válida: {url}")
        self.host, self.port = m.group(1), int(m.group(2) or 554)
        self.url = f"rtsp://{self.host}:{self.port}{m.group(3)}"
        self.user, self.password, self.timeout = user, password, timeout
        self.cseq = 0
        self.session_id = ""
        self.realm = self.nonce = None
        self.sock: socket.socket | None = None
        self.buf = b""
        self.tracks: list[Track] = []

    def __enter__(self):
        self.sock = socket.create_connection((self.host, self.port), self.timeout)
        return self

    def __exit__(self, *exc):
        try:
            if self.session_id:
                self._send("TEARDOWN", self.url, wait=False)
        except OSError:
            pass
        self.sock.close()

    # -- petición/respuesta
    def _auth(self, method: str, uri: str) -> str:
        if not self.nonce:
            return ""
        ha1 = hashlib.md5(f"{self.user}:{self.realm}:{self.password}".encode()).hexdigest()
        ha2 = hashlib.md5(f"{method}:{uri}".encode()).hexdigest()
        resp = hashlib.md5(f"{ha1}:{self.nonce}:{ha2}".encode()).hexdigest()
        return (f'Authorization: Digest username="{self.user}", realm="{self.realm}", '
                f'nonce="{self.nonce}", uri="{uri}", response="{resp}"\r\n')

    def _send(self, method: str, uri: str, headers: str = "", wait: bool = True):
        for _ in range(2):
            self.cseq += 1
            sess = f"Session: {self.session_id}\r\n" if self.session_id else ""
            req = (f"{method} {uri} RTSP/1.0\r\nCSeq: {self.cseq}\r\n{headers}{sess}"
                   f"{self._auth(method, uri)}User-Agent: imoulocal\r\n\r\n")
            self.sock.sendall(req.encode())
            if not wait:
                return 0, "", ""
            code, head, body = self._read_response()
            if code == 401 and not self.nonce:
                self.realm = re.search(r'realm="([^"]+)"', head).group(1)
                self.nonce = re.search(r'nonce="([^"]+)"', head).group(1)
                continue
            if code != 200:
                raise RTSPError(f"{method} → {code}")
            return code, head, body
        raise RTSPError(f"{method} → 401 (¿contraseña?)")

    def _fill(self, n: int):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError("la cámara cerró la conexión")
            self.buf += chunk

    def _read_response(self):
        """Lee una respuesta RTSP, descartando paquetes RTP interleaved que lleguen antes."""
        while True:
            self._fill(1)
            if self.buf[:1] == b"$":
                self._fill(4)
                ln = struct.unpack(">H", self.buf[2:4])[0]
                self._fill(4 + ln)
                self.buf = self.buf[4 + ln:]
                continue
            while b"\r\n\r\n" not in self.buf:
                self._fill(len(self.buf) + 1)
            head, _, rest = self.buf.partition(b"\r\n\r\n")
            head = head.decode("latin-1")
            clen = int((re.search(r"(?i)\nContent-Length:\s*(\d+)", head) or [0, 0])[1])
            self.buf = rest
            self._fill(clen)
            body, self.buf = self.buf[:clen].decode("latin-1"), self.buf[clen:]
            return int(head.split()[1]), head, body

    # -- secuencia
    def open(self, audio: bool = True):
        """DESCRIBE + SETUP (TCP interleaved) + PLAY. La cámara ignora 'Scale' y con 'Speed' deja de
        enviar: las grabaciones de la SD llegan siempre a velocidad real."""
        _, head, sdp = self._send("DESCRIBE", self.url, "Accept: application/sdp\r\n")
        base = (re.search(r"(?i)\nContent-Base:\s*(\S+)", head) or [None, self.url])[1].rstrip("/")
        self.tracks = [t for t in parse_sdp(sdp) if t.kind == "video" or (audio and t.kind == "audio")]
        if not any(t.kind == "video" for t in self.tracks):
            raise RTSPError("el stream no tiene vídeo")
        for i, t in enumerate(self.tracks):
            uri = t.control if t.control.startswith("rtsp://") else f"{base}/{t.control}"
            t.channel = 2 * i
            _, head, _ = self._send("SETUP", uri, f"Transport: RTP/AVP/TCP;unicast;interleaved={2*i}-{2*i+1}\r\n")
            if not self.session_id:
                self.session_id = re.search(r"(?i)\nSession:\s*([^;\r\n]+)", head).group(1).strip()
        _, head, _ = self._send("PLAY", self.url, "Range: npt=0.000-\r\n")
        info = re.search(r"(?i)\nRTP-Info:\s*(.+)", head)
        if info:  # rtptime de cada pista para el mismo instante → sincronía audio/vídeo
            for part in info.group(1).split(","):
                rt = re.search(r"rtptime=(\d+)", part)
                for t in self.tracks:
                    if rt and t.control and t.control in part:
                        t.rtptime0 = int(rt.group(1))
        return self.tracks

    def packets(self):
        """Genera (track, paquete RTP) indefinidamente. Responde a los keepalive cada 30 s."""
        by_ch = {t.channel: t for t in self.tracks}
        last_ka = time.time()
        while True:
            if time.time() - last_ka > 30:
                self._send("GET_PARAMETER", self.url, wait=False)
                last_ka = time.time()
            self._fill(1)
            if self.buf[:1] != b"$":  # respuesta RTSP (keepalive) o fin de reproducción
                code, head, _ = self._read_response()
                continue
            self._fill(4)
            ch, ln = self.buf[1], struct.unpack(">H", self.buf[2:4])[0]
            self._fill(4 + ln)
            pkt, self.buf = self.buf[4:4 + ln], self.buf[4 + ln:]
            if ch in by_ch:
                yield by_ch[ch], pkt

    def record(self, out_path: str, seconds: float | None = None, audio: bool = True,
               progress=None) -> dict:
        """Graba a MPEG-TS hasta `seconds` (o hasta que la cámara cierre, p. ej. fin de un archivo)."""
        self.open(audio=audio)
        v = next(t for t in self.tracks if t.kind == "video")
        a = next((t for t in self.tracks if t.kind == "audio" and t.codec == "MPEG4-GENERIC"), None)
        vdep = VideoDepacketizer(v)
        adep = AACDepacketizer(a) if a else None
        stats = {"video_frames": 0, "audio_frames": 0, "bytes": 0, "codec": v.codec}
        with open(out_path, "wb") as f:
            ts = TSMuxer(f, v.codec, adep is not None)
            t_end = time.time() + seconds if seconds else None
            base: dict[int, int] = {}
            try:
                for track, pkt in self.packets():
                    if t_end and time.time() >= t_end:
                        break
                    rtp_ts = struct.unpack(">I", pkt[4:8])[0]
                    ref = track.rtptime0 if track.rtptime0 is not None else base.setdefault(id(track), rtp_ts)
                    pts = ((rtp_ts - ref) & 0xFFFFFFFF) * 90000 // track.clock
                    if pts > 0x7FFFFFFF * 90000 // track.clock:  # paquete anterior a la referencia
                        pts = 0
                    if track is v:
                        au = vdep.push(pkt)
                        if au:
                            key, data = au
                            ts.write_video(data, pts + 9000, key)  # +100 ms de margen para el decodificador
                            stats["video_frames"] += 1
                            if progress:
                                progress(stats)
                    elif adep:
                        # un paquete puede traer varias tramas AAC; cada una dura 1024 muestras
                        for k, frame in enumerate(adep.push(pkt)):
                            ts.write_audio(frame, pts + 9000 + k * 1024 * 90000 // track.clock)
                            stats["audio_frames"] += 1
            except (EOFError, TimeoutError, socket.timeout):
                # Al acabar un archivo/intervalo de la SD la cámara deja de enviar sin cerrar la conexión.
                if not stats["video_frames"]:
                    raise
            stats["bytes"] = f.tell()
        return stats


# ------------------------------------------------------------ RTP → ES ----

class VideoDepacketizer:
    """RTP H.264 (RFC 6184) / H.265 (RFC 7798) → unidades de acceso en formato Annex B."""

    def __init__(self, track: Track):
        self.h265 = track.codec == "H265"
        self.params = b""
        if self.h265:
            for k in ("sprop-vps", "sprop-sps", "sprop-pps"):
                if k in track.fmtp:
                    self.params += b"\x00\x00\x00\x01" + base64.b64decode(track.fmtp[k])
        elif "sprop-parameter-sets" in track.fmtp:
            for p in track.fmtp["sprop-parameter-sets"].split(","):
                self.params += b"\x00\x00\x00\x01" + base64.b64decode(p)
        self.nals: list[bytes] = []
        self.fu = bytearray()
        self.started = False  # no emitir nada hasta el primer fotograma clave

    def _is_key(self, nal: bytes) -> bool:
        if self.h265:
            return 16 <= (nal[0] >> 1) & 0x3F <= 21
        return nal[0] & 0x1F == 5

    def _has_params(self, nals) -> bool:
        if self.h265:
            return any((n[0] >> 1) & 0x3F == 32 for n in nals)
        return any(n[0] & 0x1F == 7 for n in nals)

    def push(self, pkt: bytes):
        cc, marker = pkt[0] & 0x0F, pkt[1] & 0x80
        off = 12 + 4 * cc
        if pkt[0] & 0x10:  # extensión
            off += 4 + 4 * struct.unpack(">H", pkt[off + 2:off + 4])[0]
        end = len(pkt) - (pkt[-1] if pkt[0] & 0x20 else 0)
        p = pkt[off:end]
        if self.h265:
            t = (p[0] >> 1) & 0x3F
            if t == 48:  # AP
                i = 2
                while i + 2 <= len(p):
                    n = struct.unpack(">H", p[i:i + 2])[0]
                    self.nals.append(p[i + 2:i + 2 + n]); i += 2 + n
            elif t == 49:  # FU
                fu = p[2]
                if fu & 0x80:
                    self.fu = bytearray([(p[0] & 0x81) | ((fu & 0x3F) << 1), p[1]])
                self.fu += p[3:]
                if fu & 0x40:
                    self.nals.append(bytes(self.fu))
            else:
                self.nals.append(p)
        else:
            t = p[0] & 0x1F
            if t == 24:  # STAP-A
                i = 1
                while i + 2 <= len(p):
                    n = struct.unpack(">H", p[i:i + 2])[0]
                    self.nals.append(p[i + 2:i + 2 + n]); i += 2 + n
            elif t == 28:  # FU-A
                fu = p[1]
                if fu & 0x80:
                    self.fu = bytearray([(p[0] & 0xE0) | (fu & 0x1F)])
                self.fu += p[2:]
                if fu & 0x40:
                    self.nals.append(bytes(self.fu))
            else:
                self.nals.append(p)
        if not marker:
            return None
        nals, self.nals = [n for n in self.nals if n], []
        key = any(self._is_key(n) for n in nals)
        if not self.started and not key:
            return None
        self.started = True
        data = b"".join(b"\x00\x00\x00\x01" + n for n in nals)
        if key and not self._has_params(nals):
            data = self.params + data
        return key, data


class AACDepacketizer:
    """RTP MPEG4-GENERIC AAC-hbr (RFC 3640) → tramas ADTS."""

    RATES = [96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350]

    def __init__(self, track: Track):
        cfg = bytes.fromhex(track.fmtp.get("config", "1408"))
        aot = cfg[0] >> 3
        self.freq_idx = ((cfg[0] & 7) << 1) | (cfg[1] >> 7)
        self.channels = (cfg[1] >> 3) & 0xF
        self.profile = max(0, aot - 1)
        self.size_len = int(track.fmtp.get("sizelength", 13))
        self.idx_len = int(track.fmtp.get("indexlength", 3))

    def adts(self, frame: bytes) -> bytes:
        n = len(frame) + 7
        return bytes([0xFF, 0xF1, (self.profile << 6) | (self.freq_idx << 2) | (self.channels >> 2),
                      ((self.channels & 3) << 6) | (n >> 11), (n >> 3) & 0xFF, ((n & 7) << 5) | 0x1F, 0xFC]) + frame

    def push(self, pkt: bytes) -> list[bytes]:
        cc = pkt[0] & 0x0F
        p = pkt[12 + 4 * cc:]
        hdr_bits = struct.unpack(">H", p[:2])[0]
        hdr_len = (hdr_bits + 7) // 8
        n_aus = hdr_bits // (self.size_len + self.idx_len)
        bits = int.from_bytes(p[2:2 + hdr_len], "big")
        sizes = []
        for i in range(n_aus):
            shift = hdr_len * 8 - (i + 1) * (self.size_len + self.idx_len)
            sizes.append((bits >> (shift + self.idx_len)) & ((1 << self.size_len) - 1))
        out, i = [], 2 + hdr_len
        for s in sizes:
            out.append(self.adts(p[i:i + s])); i += s
        return out


# ------------------------------------------------------------- MPEG-TS ----

def _crc32_mpeg(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc


class TSMuxer:
    PMT_PID, VIDEO_PID, AUDIO_PID = 0x1000, 0x100, 0x101

    def __init__(self, f, codec: str, audio: bool):
        self.f = f
        self.vtype = 0x24 if codec == "H265" else 0x1B
        self.audio = audio
        self.cc = {}
        self.frames = 0

    def _packet(self, pid: int, payload: bytes, start: bool, pcr: int | None = None):
        """Escribe un payload (PES o sección) troceado en paquetes TS de 188 bytes."""
        first = True
        while first or payload:
            fields = b""  # contenido del campo de adaptación (sin el byte de longitud)
            if first and pcr is not None:
                base = pcr & ((1 << 33) - 1)
                fields = b"\x10" + struct.pack(">IH", base >> 1, ((base & 1) << 15) | 0x7E00)
            room = 184 - (1 + len(fields) if fields else 0)
            chunk, payload = payload[:room], payload[room:]
            if fields or len(chunk) < 184:
                alen = 183 - len(chunk)  # longitud del campo de adaptación
                if alen > 0 and not fields:
                    fields = b"\x00"
                adapt = bytes([alen]) + (fields + b"\xff" * (alen - len(fields)) if alen else b"")
                afc = 0x30
            else:
                adapt, afc = b"", 0x10
            cc = self.cc.get(pid, 0)
            self.cc[pid] = (cc + 1) & 0xF
            pkt = struct.pack(">BHB", 0x47, (0x4000 if first and start else 0) | pid, afc | cc) + adapt + chunk
            assert len(pkt) == 188, len(pkt)
            self.f.write(pkt)
            first = False

    def _section(self, pid: int, table_id: int, ext: int, body: bytes):
        sec = bytes([table_id]) + struct.pack(">H", 0xB000 | (len(body) + 9)) + struct.pack(">H", ext) \
            + b"\xc1\x00\x00" + body
        sec += struct.pack(">I", _crc32_mpeg(sec))
        self._packet(pid, b"\x00" + sec, True)

    def _tables(self):
        self._section(0, 0x00, 1, struct.pack(">HH", 1, 0xE000 | self.PMT_PID))
        streams = struct.pack(">BHH", self.vtype, 0xE000 | self.VIDEO_PID, 0xF000)
        if self.audio:
            streams += struct.pack(">BHH", 0x0F, 0xE000 | self.AUDIO_PID, 0xF000)
        self._section(self.PMT_PID, 0x02, 1, struct.pack(">HH", 0xE000 | self.VIDEO_PID, 0xF000) + streams)

    @staticmethod
    def _pts(v: int, marker: int) -> bytes:
        v &= (1 << 33) - 1
        return bytes([(marker << 4) | ((v >> 29) & 0x0E) | 1, (v >> 22) & 0xFF, ((v >> 14) & 0xFE) | 1,
                      (v >> 7) & 0xFF, ((v << 1) & 0xFE) | 1])

    def _pes(self, stream_id: int, data: bytes, pts: int) -> bytes:
        hdr = b"\x80\x80\x05" + self._pts(pts, 2)
        length = len(hdr) + len(data)
        return b"\x00\x00\x01" + bytes([stream_id]) + struct.pack(">H", length if length < 65536 else 0) + hdr + data

    def write_video(self, data: bytes, pts: int, key: bool):
        if key or self.frames == 0:
            self._tables()
        aud = b"\x00\x00\x00\x01\x46\x01\x50" if self.vtype == 0x24 else b"\x00\x00\x00\x01\x09\xf0"
        self._packet(self.VIDEO_PID, self._pes(0xE0, aud + data, pts), True, pcr=pts - 4500)
        self.frames += 1

    def write_audio(self, frame: bytes, pts: int):
        if self.frames:
            self._packet(self.AUDIO_PID, self._pes(0xC0, frame, pts), True)
