"""Minimal SMTP server (standard library only) to receive the camera alert emails.

Saves each message to DIR/YYYY-MM-DD/HHMMSS_<ip>.eml, extracts the attached photos next to it and appends a
line to DIR/mail.log. It does not forward anything to the internet. No STARTTLS: TLS/SSL must be disabled
on the camera.

    imou smtpserver /path/to/alerts --port 2525 --allow 192.168.1.0/24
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
            s.log(f"{ip} rejected (IP not allowed)")
            self.reply("554 Not allowed")
            return
        self.reply("220 imoulocal SMTP")
        authed = s.user is None
        mail_from, rcpts = None, []
        while True:
            raw = self.rfile.readline(4096)
            if not raw:  # connection closed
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
                        self.reply("504 Mechanism not supported")
                        continue
                except Exception:  # noqa: BLE001
                    self.reply("501 Malformed AUTH")
                    continue
                if s.user is None or (u == s.user and p == s.password):
                    authed = True
                    self.reply("235 Authenticated")
                else:
                    s.log(f"{ip} wrong password")
                    self.reply("535 Invalid credentials")
            elif cmd == "MAIL":
                if not authed:
                    self.reply("530 Authentication required")
                    continue
                mail_from, rcpts = arg.partition(":")[2].strip(), []
                self.reply("250 OK")
            elif cmd == "RCPT":
                if mail_from is None:
                    self.reply("503 MAIL missing")
                    continue
                rcpts.append(arg.partition(":")[2].strip())
                self.reply("250 OK")
            elif cmd == "DATA":
                if not rcpts:
                    self.reply("503 RCPT missing")
                    continue
                self.reply("354 End with <CRLF>.<CRLF>")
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
                        self.reply("552 Message too large")
                        return
                    data.append(raw)
                s.store(ip, mail_from, rcpts, b"".join(data))
                mail_from, rcpts = None, []
                self.reply("250 Received")
            elif cmd == "RSET":
                mail_from, rcpts = None, []
                self.reply("250 OK")
            elif cmd == "NOOP":
                self.reply("250 OK")
            elif cmd == "QUIT":
                self.reply("221 Goodbye")
                break
            elif cmd == "STARTTLS":
                self.reply("454 TLS not available (disable it on the camera)")
            else:
                self.reply("502 Command not supported")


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
            with open(self.root / "mail.log", "a") as f:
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
            name = Path(part.get_filename() or f"attachment{i}.bin").name
            out = d / f"{base}_{name}"
            out.write_bytes(payload)
            fotos.append(out.name)
        self.log(f"{ip} mail from {mail_from} '{msg.get('Subject', '')}'"
                 + (f" attachments: {', '.join(fotos)}" if fotos else "") + f" → {eml.relative_to(self.root)}")
        return eml


def serve(root, user=None, password=None, bind="0.0.0.0", port=2525, allow=None):
    srv = SMTPServer(root, user, password, bind, port, allow)
    print(f"SMTP on {bind}:{port}, folder {srv.root}"
          + (f", only {', '.join(map(str, srv.allow))}" if srv.allow else "")
          + (" (with user)" if user else " (no user)"))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
