"""RTSP (port 554): live video, playback of recordings and snapshots.

Dahua URLs:
  live:        rtsp://IP:554/cam/realmonitor?channel=1&subtype=0   (0 = main, 1 = sub)
  playback:    rtsp://IP:554/cam/playback?channel=1&subtype=0&starttime=YYYY_MM_DD_HH_MM_SS&endtime=...
               (without subtype=0 the camera replies 404)
  SD file:     rtsp://IP:554/mnt/sd/AAAA-MM-DD/001/dav/HH/....dav   (path as returned by mediaFileFind)
"""
from __future__ import annotations

import hashlib
import re
import socket
from datetime import datetime
from urllib.parse import quote


def live_url(host: str, user: str | None = None, password: str | None = None,
             subtype: int = 0, port: int = 554) -> str:
    auth = f"{quote(user, safe='')}:{quote(password, safe='')}@" if user and password else ""
    return f"rtsp://{auth}{host}:{port}/cam/realmonitor?channel=1&subtype={subtype}"


def _ts(t: datetime | str) -> str:
    if isinstance(t, str):
        t = datetime.strptime(t, "%Y-%m-%d %H:%M:%S")
    return t.strftime("%Y_%m_%d_%H_%M_%S")


def playback_url(host: str, start, end, user: str | None = None, password: str | None = None,
                 port: int = 554) -> str:
    auth = f"{quote(user, safe='')}:{quote(password, safe='')}@" if user and password else ""
    return (f"rtsp://{auth}{host}:{port}/cam/playback?channel=1&subtype=0"
            f"&starttime={_ts(start)}&endtime={_ts(end)}")


def file_url(host: str, path: str, user: str | None = None, password: str | None = None,
             port: int = 554) -> str:
    """RTSP URL of a microSD file (FilePath from mediaFileFind)."""
    auth = f"{quote(user, safe='')}:{quote(password, safe='')}@" if user and password else ""
    return f"rtsp://{auth}{host}:{port}{path}"


def describe(url_no_auth: str, user: str, password: str, timeout: float = 8) -> tuple[int, str]:
    """Performs an RTSP DESCRIBE with digest authentication. Returns (code, SDP or headers).
    Used to verify credentials and that the stream exists, without needing ffmpeg."""
    m = re.match(r"rtsp://([^/:]+)(?::(\d+))?(/.*)", url_no_auth)
    host, port = m.group(1), int(m.group(2) or 554)

    def send(s, cseq, auth=""):
        req = (f"DESCRIBE {url_no_auth} RTSP/1.0\r\nCSeq: {cseq}\r\nAccept: application/sdp\r\n"
               f"{auth}User-Agent: imoulocal\r\n\r\n")
        s.sendall(req.encode())
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        head, _, rest = data.partition(b"\r\n\r\n")
        head = head.decode("latin-1")
        clen = re.search(r"(?i)Content-Length:\s*(\d+)", head)
        if clen:
            while len(rest) < int(clen.group(1)):
                rest += s.recv(4096)
        return int(head.split()[1]), head, rest.decode("latin-1")

    with socket.create_connection((host, port), timeout) as s:
        code, head, body = send(s, 1)
        if code == 401:
            realm = re.search(r'realm="([^"]+)"', head).group(1)
            nonce = re.search(r'nonce="([^"]+)"', head).group(1)
            ha1 = hashlib.md5(f"{user}:{realm}:{password}".encode()).hexdigest()
            ha2 = hashlib.md5(f"DESCRIBE:{url_no_auth}".encode()).hexdigest()
            resp = hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode()).hexdigest()
            auth = (f'Authorization: Digest username="{user}", realm="{realm}", nonce="{nonce}", '
                    f'uri="{url_no_auth}", response="{resp}"\r\n')
            code, head, body = send(s, 2, auth)
        return code, body or head


def snapshot(url: str, out_path: str, timeout: float = 15) -> str:
    """Saves one JPEG frame from the stream. Requires PyAV (pip install av)."""
    try:
        import av  # type: ignore
    except ImportError:
        raise RuntimeError("To take snapshots, install PyAV:  pip install av")
    with av.open(url, options={"rtsp_transport": "tcp", "stimeout": str(int(timeout * 1e6))},
                 timeout=timeout) as c:
        for frame in c.decode(video=0):  # first decodable frame
            frame.to_image().save(out_path, quality=90)
            return out_path
    raise RuntimeError("no frame received")
