"""Tests sin red: formatos y criptografía verificados contra la cámara real / ConfigTool."""
import base64
import json
import struct

import pytest
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from imoulocal import cli, dhip, dvrip, rtsp


def test_dhip_pack_has_nul_and_lengths():
    pkt = dhip.pack({"method": "x"})
    assert pkt[:8] == b"\x20\x00\x00\x00DHIP"
    n1, n2 = struct.unpack("<I", pkt[16:20])[0], struct.unpack("<I", pkt[24:28])[0]
    assert n1 == n2 == len(pkt) - 32
    assert pkt.endswith(b"}\x00")
    assert dhip.unpack(pkt) == {"method": "x"}


def test_init_payload_roundtrip_matches_configtool_format():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    p = dhip.encrypt_payload(key.public_key(), {"Mail": "", "name": "admin", "pwd": "Prueba1234"})
    assert set(p) == {"cipher", "content", "salt", "uni"} and p["cipher"] == "AES-128" and p["uni"] == 1
    assert len(p["salt"]) == 512
    aes = key.decrypt(bytes.fromhex(p["salt"]), padding.PKCS1v15())
    assert len(aes) == 16
    d = Cipher(algorithms.AES(aes), modes.ECB()).decryptor()
    text = (d.update(base64.b64decode(p["content"])) + d.finalize()).rstrip(b"\x00").decode()
    # Mismo texto que envía ConfigTool (capturado con tools/fake_cam.py)
    assert text == '{ "Mail" : "", "name" : "admin", "pwd" : "Prueba1234" }\n'


@pytest.mark.parametrize("pwd,ok", [("Prueba1234", True), ("corta1", False), ("soloLetras", True),
                                    ("12345678", False), ("Mala;clave1", False)])
def test_validate_password(pwd, ok):
    assert (dhip.validate_password(pwd) is None) == ok


def test_device_init_bits():
    assert dhip.Device("1", "m", {"Init": 1157}).initialized is False
    assert dhip.Device("1", "m", {"Init": 1158}).initialized is True
    assert dhip.Device("1", "m", {"Init": 1162}).initialized is True


def test_gen1_hash_known_value():
    # Valor de referencia del algoritmo "DahuaHash" (admin -> 6QNMIQGe)
    assert dvrip.gen1_hash("admin") == "6QNMIQGe"


def test_login_hash_shape():
    h = dvrip.login_hash("admin", "x", "Login to ABC", "123")
    user, _, rest = h.partition("&&")
    assert user == "admin" and len(rest) == 64 and rest == rest.upper()


def test_redact_hides_secrets_only():
    r = dvrip.redact({"SSID": "a", "Keys": ["k", "", "", ""], "Password": "p", "Enable": True})
    assert r == {"SSID": "a", "Keys": "<OCULTO>", "Password": "<OCULTO>", "Enable": True}


def test_rtsp_urls():
    assert rtsp.live_url("1.2.3.4") == "rtsp://1.2.3.4:554/cam/realmonitor?channel=1&subtype=0"
    u = rtsp.playback_url("1.2.3.4", "2026-12-07 20:05:08", "2026-12-07 20:06:08", "admin", "p@ss")
    assert "subtype=0" in u and "starttime=2026_12_07_20_05_08" in u and "admin:p%40ss@" in u


def test_set_path():
    t = {"wlan0": {"Network": {"DhcpEnable": True}}, "RTP": [{"Port": 1}]}
    cli.set_path(t, "wlan0.Network.DhcpEnable", False)
    cli.set_path(t, "RTP.0.Port", 2)
    assert t["wlan0"]["Network"]["DhcpEnable"] is False and t["RTP"][0]["Port"] == 2
    with pytest.raises(KeyError):
        cli.set_path(t, "wlan0.NoExiste", 1)


def test_call_refuses_dangerous_without_flag(monkeypatch):
    # Debe salir ANTES de conectar con ninguna cámara.
    monkeypatch.setattr(cli, "client", lambda a: (_ for _ in ()).throw(AssertionError("no debe conectar")))
    with pytest.raises(SystemExit) as e:
        cli.main(["--host", "192.0.2.1", "call", "devStorage.formatPatition"])
    assert "puede dañar" in str(e.value)


def test_dst_active_eu_rules():
    from datetime import datetime, timezone
    from imoulocal import dvrip
    loc = {"DSTEnable": True, "DSTStart": {"Month": 3, "Week": -1, "Day": 0, "Hour": 2},
           "DSTEnd": {"Month": 10, "Week": -1, "Day": 0, "Hour": 3}}
    u = lambda s: datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
    assert not dvrip.dst_active(loc, 1, u("2027-03-28 00:59"))
    assert dvrip.dst_active(loc, 1, u("2027-03-28 01:00"))
    assert dvrip.dst_active(loc, 1, u("2027-10-31 00:59"))
    assert not dvrip.dst_active(loc, 1, u("2027-10-31 01:00"))
    assert not dvrip.dst_active(dict(loc, DSTEnable=False), 1, u("2027-07-01 12:00"))


def test_ts_pat_crc_matches_ffmpeg():
    import io
    from imoulocal.rtsprec import TSMuxer
    f = io.BytesIO()
    TSMuxer(f, "H265", True)._tables()
    pkt = f.getvalue()[:188]
    start = 4 + (1 + pkt[4] if pkt[3] & 0x20 else 0)   # tras el campo de adaptación (relleno)
    pointer = pkt[start]
    pat = pkt[start + 1 + pointer:start + 1 + pointer + 16]
    # PAT que escribe ffmpeg para el programa 1 con PMT en 0x1000 (CRC conocido 2ab104b2)
    assert pat == bytes.fromhex("00b00d0001c100000001f0002ab104b2")
    assert len(f.getvalue()) % 188 == 0


def test_h265_fu_reassembly_and_params():
    import base64, struct
    from imoulocal.rtsprec import Track, VideoDepacketizer
    vps, sps, pps = b"\x40\x01\xaa", b"\x42\x01\xbb", b"\x44\x01\xcc"
    tr = Track("video", "H265", 90000, "trackID=0", {
        "sprop-vps": base64.b64encode(vps).decode(), "sprop-sps": base64.b64encode(sps).decode(),
        "sprop-pps": base64.b64encode(pps).decode()})
    d = VideoDepacketizer(tr)
    idr = bytes([19 << 1, 1]) + b"X" * 10   # NAL IDR_W_RADL
    hdr = lambda m: struct.pack(">BBHII", 0x80, 0x80 * m | 98, 1, 0, 0)
    fu = lambda s, e, part: hdr(e) + bytes([49 << 1, 1, (0x80 if s else 0) | (0x40 if e else 0) | 19]) + part
    assert d.push(fu(1, 0, idr[2:7])) is None
    key, data = d.push(fu(0, 1, idr[7:]))
    sc = b"\x00\x00\x00\x01"
    assert key and data == sc + vps + sc + sps + sc + pps + sc + idr


def test_aac_adts_header():
    from imoulocal.rtsprec import AACDepacketizer, Track
    a = AACDepacketizer(Track("audio", "MPEG4-GENERIC", 16000, "trackID=1",
                              {"config": "1408", "sizelength": "13", "indexlength": "3"}))
    assert (a.profile, a.freq_idx, a.channels) == (1, 8, 1)   # AAC-LC, 16 kHz, mono
    rtp = bytes(12) + b"\x00\x10" + ((5 << 3).to_bytes(2, "big")) + b"ABCDE"
    (frame,) = a.push(rtp)
    assert frame[:2] == b"\xff\xf1" and frame[7:] == b"ABCDE"
    assert ((frame[3] & 3) << 11 | frame[4] << 3 | frame[5] >> 5) == 12


def test_start_events_real_notification():
    from imoulocal.cli import start_events
    # formato de una notificación real de una IPC-F42 (persona detectada)
    ev = {"method": "client.notifyEventStream", "params": {"SID": 2296442017, "eventList": [
        {"Code": "SmartMotionHuman", "Action": "Start", "Index": 0,
         "Data": {"LocaleTime": "2026-12-08 14:36:34", "UTC": 1796736994, "Name": "IPC"}}]}}
    stop = {"params": {"eventList": [{"Code": "VideoMotion", "Action": "Stop", "Index": 0, "Data": {}}]}}
    assert start_events(ev, {"SmartMotionHuman"}) == [("2026-12-08 14:36:34", "SmartMotionHuman")]
    assert start_events(ev, {"VideoMotion"}) == []
    assert start_events(stop, {"VideoMotion"}) == []
    assert start_events(None, {"VideoMotion"}) == []


def test_onvif_ptz_continuous_move_body(monkeypatch=None):
    from imoulocal import onvif
    sent = []
    orig_soap, orig_sleep = onvif.soap, __import__("time").sleep
    onvif.soap = lambda host, svc, body, u=None, p=None, timeout=15: (sent.append((svc, body)) or "<ok/>")
    __import__("time").sleep = lambda s: None
    try:
        onvif.ptz_move("h", "u", "p", pan=-2, tilt=0.5, zoom=0, seconds=1.5, token="Profile000")
    finally:
        onvif.soap = orig_soap
        __import__("time").sleep = orig_sleep
    (svc1, move), (svc2, stop) = sent
    assert svc1 == svc2 == "ptz_service"
    assert "<ContinuousMove" in move and "<ProfileToken>Profile000</ProfileToken>" in move
    assert 'x="-1.000" y="0.500"' in move          # pan recortado a -1
    assert "<Timeout>PT1.5S</Timeout>" in move
    assert "<Stop" in stop and "<PanTilt>true</PanTilt>" in stop


def test_resolution_names():
    from imoulocal.web import res_label, res_name, res_size
    assert res_size("1080P") == (1920, 1080) and res_size("1_3M") == (1280, 960) and res_size("2304x1296") == (2304, 1296)
    assert res_name(2560, 1440, ["2560x1440", "1080P"]) == "2560x1440"
    assert res_name(1920, 1080, ["2560x1440", "1080P"]) == "1080P"
    assert res_name(1000, 500, ["1080P"]) == "1000x500"
    assert res_label("2560x1440") == "2560×1440 (4 MP)"


class _FakeCam:
    """Cliente DVRIP simulado para probar la web sin cámara."""

    def __init__(self, tables):
        self.tables, self.sets = tables, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def get_config(self, n):
        import copy
        return copy.deepcopy(self.tables[n])

    def set_config(self, n, t):
        self.sets.append(n)
        self.tables[n] = t


def _post(app, path, data):
    import io, urllib.parse
    from imoulocal import web
    H = web.make_handler(app, False)
    body = urllib.parse.urlencode(data).encode()
    h = H.__new__(H)
    h.path, h.headers = path, {"Content-Length": str(len(body)), "Cookie": ""}
    h.rfile, h.wfile = io.BytesIO(body), io.BytesIO()
    h.request_version, h.requestline, h.command = "HTTP/1.1", f"POST {path} HTTP/1.1", "POST"
    h.client_address = ("127.0.0.1", 0)
    h.do_POST()
    return urllib.parse.unquote(h.wfile.getvalue().decode("utf-8", "replace"))


def test_access_filter_guard_blocks_lockout():
    from imoulocal import web
    cam = _FakeCam({"AccessFilter": {"Enable": False, "Type": "TrustList", "BannedEnable": [], "BannedList": [],
                                     "TrustEnable": [], "TrustList": []},
                    "Multicast": {"RTP": [{"Enable": True}, {"Enable": True}]}, "Telnet": {"Enable": False}})
    app = web.App(["127.0.0.1"], "admin", "x")
    app.client = lambda host: cam
    app.backup = lambda n, t: None
    # lista que NO incluye este equipo → se niega y no guarda nada
    out = _post(app, "/s/security", {"f0": "1", "f1": "10.99.99.1", "f2": "1", "f3": "0"})
    assert "perderías el acceso" in out and cam.sets == [], (out[-700:], cam.sets)
    # lista con la IP de este equipo hacia la cámara (127.0.0.1) → se guarda
    out = _post(app, "/s/security", {"f0": "1", "f1": "127.0.0.0/8\n10.99.99.1", "f2": "1", "f3": "0"})
    assert cam.sets == ["AccessFilter"]
    assert cam.tables["AccessFilter"]["TrustList"] == ["127.0.0.0/8", "10.99.99.1"]
    assert cam.tables["AccessFilter"]["TrustEnable"] == [True, True]


def test_recording_schedule_masks():
    from imoulocal import webforms
    rec = [{"TimeSection": [["393222 00:00:00-23:59:59"] + ["0 00:00:00-23:59:59"] * 5 for _ in range(8)]}]
    assert webforms.recsched_read(rec) == "motion"            # 0x60006: detección + alarma, ambos flujos
    webforms.recsched_write(rec, "continuous")
    assert rec[0]["TimeSection"][3][0] == f"{7 | 7 << 16} 00:00:00-23:59:59"
    assert webforms.recsched_read(rec) == "continuous"
    rec[0]["TimeSection"][2][1] = "2 08:00:00-20:00:00"
    assert webforms.recsched_read(rec) == "custom"
    webforms.recsched_write(rec, "custom")                    # personalizado: no se toca
    assert rec[0]["TimeSection"][2][1] == "2 08:00:00-20:00:00"


def test_webforms_wildcard_paths():
    from imoulocal.webforms import get_path, set_path
    t = {"RTP": [{"Enable": True}, {"Enable": False}]}
    assert get_path(t, "RTP.*.Enable") is True
    set_path(t, "RTP.*.Enable", False)
    assert t == {"RTP": [{"Enable": False}, {"Enable": False}]}


def test_ftpserver_upload_and_confinement():
    import ftplib, io, tempfile, threading
    from pathlib import Path
    from imoulocal.ftpserver import FTPServer
    root = Path(tempfile.mkdtemp())
    srv = FTPServer(root / "ftp", "cam", "secreto123", bind="127.0.0.1", port=0, allow=["127.0.0.0/8"])
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        with ftplib.FTP() as f:
            f.connect("127.0.0.1", port, timeout=5)
            try:
                f.login("cam", "mala")
                assert False, "debía rechazar la contraseña"
            except ftplib.error_perm:
                pass
        with ftplib.FTP() as f:
            f.connect("127.0.0.1", port, timeout=5)
            f.login("cam", "secreto123")
            f.mkd("share/2026-12-08")
            f.cwd("share/2026-12-08")
            f.storbinary("STOR clip.dav", io.BytesIO(b"x" * 100000))
            assert "clip.dav" in f.nlst()
            assert f.size("clip.dav") == 100000
            f.storbinary("STOR ../../../../fuera.txt", io.BytesIO(b"no"))   # confinado: acaba en la raíz
        assert (root / "ftp/share/2026-12-08/clip.dav").stat().st_size == 100000
        assert not (root / "fuera.txt").exists() and (root / "ftp/fuera.txt").exists()
        srv.allow = [__import__("ipaddress").ip_network("10.0.0.0/8")]
        with ftplib.FTP() as f:
            try:
                f.connect("127.0.0.1", port, timeout=5)
                assert False, "debía rechazar la IP"
            except ftplib.error_temp:
                pass
    finally:
        srv.shutdown()
        srv.server_close()


def test_smtpserver_receives_mail_with_photo():
    import smtplib, tempfile, threading
    from email.message import EmailMessage
    from pathlib import Path
    from imoulocal.smtpserver import SMTPServer
    root = Path(tempfile.mkdtemp())
    srv = SMTPServer(root, "cam", "secreto123", bind="127.0.0.1", port=0, allow=["127.0.0.0/8"])
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = "ipc@casa", "yo@casa", "IPC Message"
        m.set_content("Motion detect\n.\nlinea que empieza por punto")
        m.add_attachment(b"\xff\xd8JPEGDATA", maintype="image", subtype="jpeg", filename="foto.jpg")
        with smtplib.SMTP("127.0.0.1", srv.server_address[1], timeout=5) as c:
            try:
                c.login("cam", "mala")
                assert False
            except smtplib.SMTPAuthenticationError:
                pass
            c.login("cam", "secreto123")
            c.send_message(m)
        day = next(root.glob("20*"))
        fotos = list(day.glob("*_foto.jpg"))
        assert fotos and fotos[0].read_bytes() == b"\xff\xd8JPEGDATA"
        eml = next(day.glob("*.eml")).read_text()
        assert "linea que empieza por punto" in eml and "\n.\n" in eml.replace("\r\n", "\n")
        assert "correo de" in (root / "correo.log").read_text()
    finally:
        srv.shutdown()
        srv.server_close()
