"""Servidor FTP mínimo (solo biblioteca estándar) para que las cámaras suban grabaciones y fotos a este PC.

* Solo modo pasivo (PASV/EPSV), que es el que usan las cámaras detrás de NAT/WiFi.
* Un usuario y contraseña; opcionalmente, lista de IPs permitidas.
* Todo queda confinado en la carpeta raíz: rutas con ".." o absolutas fuera de ella se rechazan.
* Permite subir (STOR/APPE), crear carpetas, listar, renombrar y borrar dentro de la raíz.

    imou ftpserver /ruta/copias --port 2121 --user camaras --password XXXX --allow 192.168.1.0/24
"""
from __future__ import annotations

import ipaddress
import os
import socket
import socketserver
import threading
import time
from datetime import datetime
from pathlib import Path, PurePosixPath


class FTPHandler(socketserver.StreamRequestHandler):
    server: "FTPServer"

    def reply(self, code: int, text: str):
        self.wfile.write(f"{code} {text}\r\n".encode("utf-8", "replace"))
        self.wfile.flush()

    def log(self, msg: str):
        self.server.log(f"{self.client_address[0]} {msg}")

    # -- rutas confinadas en la raíz
    def resolve(self, arg: str) -> Path:
        p = PurePosixPath(arg) if arg.startswith("/") else PurePosixPath(self.cwd) / arg
        parts = []
        for part in p.parts:
            if part in ("/", ""):
                continue
            if part == ".":
                continue
            if part == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(part)
        real = (self.server.root / Path(*parts)) if parts else self.server.root
        real = real.resolve()
        if real != self.server.root and self.server.root not in real.parents:
            raise PermissionError(arg)
        return real

    def virtual(self, real: Path) -> str:
        rel = real.relative_to(self.server.root).as_posix()
        return "/" if rel == "." else "/" + rel

    # -- datos (pasivo)
    def open_passive(self):
        if self.pasv:
            self.pasv.close()
        self.pasv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        lo, hi = self.server.pasv_ports or (0, 0)
        for port in range(lo, hi + 1):
            try:
                self.pasv.bind((self.request.getsockname()[0], port))
                break
            except OSError:
                if port == hi:
                    raise
        else:
            self.pasv.bind((self.request.getsockname()[0], 0))
        self.pasv.listen(1)
        self.pasv.settimeout(30)
        return self.pasv.getsockname()

    def data_conn(self):
        if not self.pasv:
            raise ConnectionError("sin PASV")
        conn, addr = self.pasv.accept()
        self.pasv.close()
        self.pasv = None
        if addr[0] != self.client_address[0]:
            conn.close()
            raise PermissionError("conexión de datos desde otra IP")
        return conn

    def handle(self):
        ip = self.client_address[0]
        if not self.server.ip_ok(ip):
            self.log("rechazada (IP no permitida)")
            self.reply(421, "No permitido")
            return
        self.cwd, self.user, self.authed, self.pasv, self.rnfr = "/", None, False, None, None
        self.reply(220, "imoulocal FTP listo")
        while True:
            try:
                line = self.rfile.readline(4096)
            except (ConnectionError, socket.timeout):
                break
            if not line:
                break
            line = line.decode("utf-8", "replace").rstrip("\r\n")
            cmd, _, arg = line.partition(" ")
            cmd = cmd.upper()
            try:
                if not self.dispatch(cmd, arg):
                    break
            except PermissionError:
                self.reply(550, "Ruta no permitida")
            except FileNotFoundError:
                self.reply(550, "No existe")
            except Exception as e:  # noqa: BLE001 — responder y seguir
                self.reply(451, f"Error: {e}")
        if self.pasv:
            self.pasv.close()

    def dispatch(self, cmd: str, arg: str) -> bool:
        s = self.server
        if cmd == "USER":
            self.user, self.authed = arg, False
            self.reply(331, "Contraseña, por favor")
        elif cmd == "PASS":
            if self.user == s.user and arg == s.password:
                self.authed = True
                self.log(f"login {self.user}")
                self.reply(230, "Dentro")
            else:
                self.log("contraseña incorrecta")
                time.sleep(1)
                self.reply(530, "Usuario o contraseña incorrectos")
        elif cmd == "QUIT":
            self.reply(221, "Adiós")
            return False
        elif cmd in ("SYST",):
            self.reply(215, "UNIX Type: L8")
        elif cmd == "FEAT":
            self.wfile.write(b"211-Extensiones:\r\n EPSV\r\n PASV\r\n SIZE\r\n UTF8\r\n211 Fin\r\n")
        elif cmd == "NOOP":
            self.reply(200, "OK")
        elif not self.authed:
            self.reply(530, "Inicia sesión primero")
        elif cmd == "OPTS":
            self.reply(200, "OK")
        elif cmd in ("TYPE", "MODE", "STRU"):
            self.reply(200, "OK")
        elif cmd in ("PWD", "XPWD"):
            self.reply(257, f'"{self.cwd}"')
        elif cmd in ("CWD", "XCWD"):
            p = self.resolve(arg or "/")
            if not p.is_dir():
                raise FileNotFoundError
            self.cwd = self.virtual(p)
            self.reply(250, "OK")
        elif cmd in ("CDUP", "XCUP"):
            self.cwd = self.virtual(self.resolve(".."))
            self.reply(250, "OK")
        elif cmd in ("MKD", "XMKD"):
            p = self.resolve(arg)
            p.mkdir(parents=True, exist_ok=True)
            self.reply(257, f'"{self.virtual(p)}" creado')
        elif cmd == "PASV":
            host, port = self.open_passive()
            h = host.replace(".", ",")
            self.reply(227, f"Entering Passive Mode ({h},{port >> 8},{port & 255})")
        elif cmd == "EPSV":
            _, port = self.open_passive()
            self.reply(229, f"Entering Extended Passive Mode (|||{port}|)")
        elif cmd in ("STOR", "APPE"):
            p = self.resolve(arg)
            p.parent.mkdir(parents=True, exist_ok=True)
            self.reply(150, "Enviando")
            conn = self.data_conn()
            n = 0
            with conn, open(p, "ab" if cmd == "APPE" else "wb") as f:
                while True:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    n += len(chunk)
            self.log(f"subido {self.virtual(p)} ({n / 1e6:.2f} MB)")
            self.reply(226, "Recibido")
        elif cmd in ("LIST", "NLST"):
            target = self.resolve(arg if arg and not arg.startswith("-") else ".")
            self.reply(150, "Listado")
            conn = self.data_conn()
            lines = []
            for e in sorted(target.iterdir()) if target.is_dir() else [target]:
                if cmd == "NLST":
                    lines.append(e.name)
                else:
                    st = e.stat()
                    t = datetime.fromtimestamp(st.st_mtime).strftime("%b %d %H:%M")
                    lines.append(f"{'d' if e.is_dir() else '-'}rw-r--r-- 1 ftp ftp {st.st_size:>12} {t} {e.name}")
            with conn:
                conn.sendall(("\r\n".join(lines) + ("\r\n" if lines else "")).encode())
            self.reply(226, "OK")
        elif cmd == "SIZE":
            self.reply(213, str(self.resolve(arg).stat().st_size))
        elif cmd == "DELE":
            self.resolve(arg).unlink()
            self.reply(250, "Borrado")
        elif cmd in ("RMD", "XRMD"):
            self.resolve(arg).rmdir()
            self.reply(250, "Borrado")
        elif cmd == "RNFR":
            self.rnfr = self.resolve(arg)
            if not self.rnfr.exists():
                raise FileNotFoundError
            self.reply(350, "Listo")
        elif cmd == "RNTO":
            if not self.rnfr:
                self.reply(503, "Falta RNFR")
            else:
                self.rnfr.rename(self.resolve(arg))
                self.rnfr = None
                self.reply(250, "Renombrado")
        elif cmd == "REST":
            self.reply(502, "No soportado")
        else:
            self.reply(502, "Orden no soportada")
        return True


class FTPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, root, user, password, bind="0.0.0.0", port=2121, allow=None, logfile=None, pasv_ports=None):
        self.pasv_ports = pasv_ports  # (desde, hasta) para abrir en el firewall; None = cualquiera
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.user, self.password = user, password
        self.allow = [ipaddress.ip_network(a, strict=False) for a in (allow or [])]
        self.logfile = logfile
        self._log_lock = threading.Lock()
        super().__init__((bind, port), FTPHandler)

    def ip_ok(self, ip: str) -> bool:
        return not self.allow or any(ipaddress.ip_address(ip) in n for n in self.allow)

    def log(self, msg: str):
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
        with self._log_lock:
            print(line, flush=True)
            if self.logfile:
                with open(self.logfile, "a") as f:
                    f.write(line + "\n")


def serve(root, user, password, bind="0.0.0.0", port=2121, allow=None, pasv_ports=(50100, 50109)):
    srv = FTPServer(root, user, password, bind, port, allow, logfile=os.path.join(root, "ftp.log"),
                    pasv_ports=pasv_ports)
    print(f"FTP en {bind}:{port}, carpeta {srv.root}" + (f", solo {', '.join(map(str, srv.allow))}" if srv.allow else ""))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
