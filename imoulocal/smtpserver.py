"""Servidor SMTP mínimo (solo biblioteca estándar) para recibir los correos de aviso de las cámaras.

Guarda cada mensaje en DIR/AAAA-MM-DD/HHMMSS_<ip>.eml, extrae las fotos adjuntas junto a él y anota una
línea en DIR/correo.log. No reenvía nada a internet. Sin STARTTLS: en la cámara hay que desactivar TLS/SSL.

    imou smtpserver /ruta/avisos --port 2525 --allow 192.168.1.0/24
"""
from __future__ import annotations

import base64
import email
import email.policy
import ipaddress
import socketserver
import threading
from datetime import datetime
from pathlib import Path

MAX_BYTES = 20 * 1024 * 1024


class SMTPHandler(socketserver.StreamRequestHandler):
    server: "SMTPServer"

    def reply(self, line: str):
        self.wfile.write((line + "\r\n").encode())
        self.wfile.flush()

    def readline(self) -> str:
        return self.rfile.readline(4096).decode("utf-8", "replace").rstrip("\r\n")

    def handle(self):
        ip = self.client_address[0]
        s = self.server
        if not s.ip_ok(ip):
            s.log(f"{ip} rechazada (IP no permitida)")
            self.reply("554 No permitido")
            return
        self.reply("220 imoulocal SMTP")
        authed = s.user is None
        mail_from, rcpts = None, []
        while True:
            raw = self.rfile.readline(4096)
            if not raw:  # conexión cerrada
                break
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            cmd, _, arg = line.partition(" ")
            cmd = cmd.upper()
            if cmd in ("HELO", "EHLO"):
                if cmd == "EHLO":
                    self.wfile.write(b"250-imoulocal\r\n250-AUTH PLAIN LOGIN\r\n250 SIZE %d\r\n" % MAX_BYTES)
                else:
                    self.reply("250 imoulocal")
            elif cmd == "AUTH":
                mech, _, init = arg.partition(" ")
                mech = mech.upper()
                try:
                    if mech == "PLAIN":
                        if not init:
                            self.reply("334 ")
                            init = self.readline()
                        _, u, p = base64.b64decode(init).decode().split("\0")
                    elif mech == "LOGIN":
                        self.reply("334 VXNlcm5hbWU6")
                        u = base64.b64decode(self.readline()).decode()
                        self.reply("334 UGFzc3dvcmQ6")
                        p = base64.b64decode(self.readline()).decode()
                    else:
                        self.reply("504 Mecanismo no soportado")
                        continue
                except Exception:  # noqa: BLE001
                    self.reply("501 AUTH mal formado")
                    continue
                if s.user is None or (u == s.user and p == s.password):
                    authed = True
                    self.reply("235 Autenticado")
                else:
                    s.log(f"{ip} contraseña incorrecta")
                    self.reply("535 Credenciales incorrectas")
            elif cmd == "MAIL":
                if not authed:
                    self.reply("530 Autenticación requerida")
                    continue
                mail_from, rcpts = arg.partition(":")[2].strip(), []
                self.reply("250 OK")
            elif cmd == "RCPT":
                if mail_from is None:
                    self.reply("503 Falta MAIL")
                    continue
                rcpts.append(arg.partition(":")[2].strip())
                self.reply("250 OK")
            elif cmd == "DATA":
                if not rcpts:
                    self.reply("503 Falta RCPT")
                    continue
                self.reply("354 Termina con <CRLF>.<CRLF>")
                data, size = [], 0
                while True:
                    raw = self.rfile.readline(65536)
                    if not raw:
                        return
                    if raw in (b".\r\n", b".\n"):
                        break
                    if raw.startswith(b".."):
                        raw = raw[1:]
                    size += len(raw)
                    if size > MAX_BYTES:
                        self.reply("552 Mensaje demasiado grande")
                        return
                    data.append(raw)
                s.store(ip, mail_from, rcpts, b"".join(data))
                mail_from, rcpts = None, []
                self.reply("250 Recibido")
            elif cmd == "RSET":
                mail_from, rcpts = None, []
                self.reply("250 OK")
            elif cmd == "NOOP":
                self.reply("250 OK")
            elif cmd == "QUIT":
                self.reply("221 Adiós")
                break
            elif cmd == "STARTTLS":
                self.reply("454 TLS no disponible (desactívalo en la cámara)")
            else:
                self.reply("502 Orden no soportada")


class SMTPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, root, user=None, password=None, bind="0.0.0.0", port=2525, allow=None):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.user, self.password = user, password
        self.allow = [ipaddress.ip_network(a, strict=False) for a in (allow or [])]
        self._lock = threading.Lock()
        super().__init__((bind, port), SMTPHandler)

    def ip_ok(self, ip: str) -> bool:
        return not self.allow or any(ipaddress.ip_address(ip) in n for n in self.allow)

    def log(self, msg: str):
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
        with self._lock:
            print(line, flush=True)
            with open(self.root / "correo.log", "a") as f:
                f.write(line + "\n")

    def store(self, ip, mail_from, rcpts, raw: bytes) -> Path:
        now = datetime.now()
        d = self.root / f"{now:%Y-%m-%d}"
        d.mkdir(exist_ok=True)
        base = f"{now:%H%M%S_%f}"[:-3] + f"_{ip}"
        eml = d / f"{base}.eml"
        eml.write_bytes(raw)
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        fotos = []
        for i, part in enumerate(msg.iter_attachments()):
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            name = Path(part.get_filename() or f"adjunto{i}.bin").name
            out = d / f"{base}_{name}"
            out.write_bytes(payload)
            fotos.append(out.name)
        self.log(f"{ip} correo de {mail_from} «{msg.get('Subject', '')}»"
                 + (f" adjuntos: {', '.join(fotos)}" if fotos else "") + f" → {eml.relative_to(self.root)}")
        return eml


def serve(root, user=None, password=None, bind="0.0.0.0", port=2525, allow=None):
    srv = SMTPServer(root, user, password, bind, port, allow)
    print(f"SMTP en {bind}:{port}, carpeta {srv.root}" + (f", solo {', '.join(map(str, srv.allow))}" if srv.allow else "")
          + (" (con usuario)" if user else " (sin usuario)"))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
