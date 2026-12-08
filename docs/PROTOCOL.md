# Imou (Dahua) camera protocols — what we learned

Researched on an **Imou IPC-F42-D** (`Vendor: LC`, Fullhan FH8852 SoC, firmware `2.800.0000000.18.R`,
2024-05-24) and also checked on another IPC-F42-D (17.R) and an IPC-F42 (SigmaStar SSC327DE, 16.R):
same DVRIP login, same configuration, same RTSP and same ONVIF snapshot.
Everything verified against real cameras except where noted.

| Port | Protocol | Purpose | Status on this firmware |
|---|---|---|---|
| UDP 37810 (multicast 239.255.255.251) | DHIP | discovery, initialization | ✅ |
| TCP 37777 | DVRIP | login + JSON-RPC (all configuration) | ✅ |
| TCP 554 | RTSP | live video, playback, SD files | ✅ |
| TCP 80 | HTTP | web / CGI | ❌ accepts the connection but never responds |
| UDP 5050 | binary DVRIP (legacy discovery) | — | the camera sends announcements |

---

## 1. DHIP (UDP 37810) — no login

### Packet format
```
20 00 00 00 'D' 'H' 'I' 'P'   00×8   LEN(u32 LE) 00000000   LEN(u32 LE) 00000000   JSON + 00
```
- 32-byte header. `LEN` includes the **trailing null byte**: the real camera terminates the JSON with `\0`.
  ConfigTool **ignores** responses without that `\0` (this bit us with the fake camera).
- Requests addressed to a specific camera carry `"mac"` at the top level of the JSON; only that camera responds.
- `"uni": 1` in `params` → the camera responds **unicast** to the sender (otherwise multicast).
- The camera **silently ignores** malformed requests or unknown methods (no error), and stops
  responding for a while when hit with bursts → space requests ~1 s apart.

### Discovery
```json
{"method":"DHDiscover.search","params":{"mac":"","uni":1}}
```
Response `client.notifyDevInfo` with `deviceInfo`: `DeviceType`, `SerialNo`, `IPv4Address{IPAddress,SubnetMask,DefaultGateway,DhcpEnable}`,
`Version`, `Vendor`, `Init`, `Port` (37777), `HttpPort`…

`Init` is a bit field; **the 2 low bits**: `1` = uninitialized, `2` = initialized, `0` = not supported.
(Observed: 1157 → uninitialized; 1158/1162 → initialized.)

With both wired **and** WiFi active, the camera has two IPs and sometimes only one of them responds → identify by
serial number, not by MAC/IP.

**192.168.1.108 is Dahua's factory (fallback) IP** and several cameras may hold it at the same time → never
identify a camera by that IP.

### Initialization (setting the admin password)
1. `{"mac":M,"method":"Security.getEncryptInfo","params":{"uni":1}}`
   → `client.notifyEncryptInfo {"asymmetric":"RSA","pub":"N:<hex>,E:010001","cipher":["AES"]}` (RSA-2048)
2. `{"id":1,"mac":M,"method":"DevInit.account","params":{"cipher":"AES-128","content":C,"salt":S,"uni":1}}`
   - AES key: **16 random bytes** (binary)
   - `salt` = RSA-PKCS#1 v1.5(AES key), in **hexadecimal** (512 characters)
   - `content` = base64(AES-128-**ECB**(plaintext, zero-padded)), where the plaintext is exactly:
     ```
     { "Mail" : "user@example.com", "name" : "admin", "pwd" : "Password" }\n
     ```
   → `client.notifyDevInit {"result": true}`
3. ConfigTool then sends `DevInit.access` (same encryption). It is **not required** to set the password.

Password rules (from `userManager.getCaps`): 8–32 characters, at least 2 types out of
{digits, lowercase, uppercase}; ConfigTool additionally rejects `' " ; : &`.

**How it was figured out:** `tools/fake_cam.py` makes a PC announce itself as an uninitialized camera with its own
RSA key; ConfigTool encrypts with that key and the content can be decrypted.

#### ConfigTool and /22 masks
ConfigTool (Windows) reports "otro segmento de red" ("different network segment") and **sends nothing** if the network is not /24, even when the PC and
camera are on the same /22 subnet. Workaround if using ConfigTool: temporarily set the PC's interface
to netmask 255.255.255.0. `imou init` does not have this problem (it goes over multicast and MAC).

---

## 2. DVRIP (TCP 37777) — login and JSON-RPC

### Login
1. Send 32 bytes: `a0 01 00 00` + 20×`00` + `05 02 01 01 00 00 a1 aa`
   → header `b0 00 …` + text `Realm:Login to <hex>\r\nRandom:<n>\r\n\r\n`
2. Send `a0 05 00 00` + LEN(u32 LE) + 16×`00` + `05 02 00 08 00 00 a1 aa` + HASH, with
   ```
   gen2 = MD5u(user:realm:pwd)
   HASH = user + "&&" + MD5u(user:random:gen2) + MD5u(user:random:gen1(pwd))
   ```
   `MD5u` = MD5 in uppercase hexadecimal; `gen1` = MD5 compressed to 8 characters (see `dvrip.gen1_hash`).
3. Response: 32-byte header. Bytes 8–9 = code (`00 08` OK, `01 00` wrong password — bytes
   28–29 = remaining attempts —, `01 04` locked, `01 11` uninitialized…). Bytes 16–19 = SessionID.

Lockout: `General.LockLoginTimes` = 5 attempts, `LoginFailLockTime` = 300 s.

### JSON-RPC calls
```
f6 00 00 00  LEN  ID  00000000  LEN  00000000  SESSION  00000000   + JSON
```
(all u32 little-endian). JSON: `{"method","params","id","session"[,"object"]}`.

- **Instance-based services**: first `<service>.factory.instance` / `.factory.create` → `result` is an
  integer (object id), and subsequent calls carry `"object": id`.
- `<service>.listMethod` returns each service's methods (per-service introspection; the global
  `system.listService` does not exist on this firmware).
- Keepalive: `global.keepAlive {"timeout":60,"active":true}`.
- Notifications (events) arrive as messages without `id` on the same socket.

### Configuration
`configManager.getConfig {"name": N}` → `params.table`;
`configManager.setConfig {"name": N, "table": T, "options": []}`.
List of sections present on this camera: `imou config list` (52). See `docs/API.md`.

---

## 3. RTSP (TCP 554)

Digest authentication (realm = the same `Login to <hex>` as in the DVRIP login).

| Use | URL |
|---|---|
| Live, main stream (2560×1440 H.265) | `rtsp://IP:554/cam/realmonitor?channel=1&subtype=0` |
| Live, sub stream | `…&subtype=1` |
| Playback by time range | `rtsp://IP:554/cam/playback?channel=1&subtype=0&starttime=AAAA_MM_DD_HH_MM_SS&endtime=…` — **without `subtype=0` it returns 404** |
| microSD file | `rtsp://IP:554/mnt/sd/AAAA-MM-DD/001/dav/HH/HH.MM.SS-HH.MM.SS[M][0@0][0].dav` (path from `mediaFileFind`) |

Playback times are the camera's (in its configured time zone).

### Recording without ffmpeg (`imoulocal/rtsprec.py`)
- SDP: main **H.265** (pt 98, `sprop-vps/sps/pps`), sub **H.264** (pt 96, `packetization-mode=1`),
  audio **AAC-LC 16 kHz mono** (`MPEG4-GENERIC`, `AAC-hbr`, `config=1408`). Keyframe every 2 s.
- Transport `RTP/AVP/TCP;interleaved`, digest with the same nonce for all requests.
- `RTP-Info` gives `rtptime=0` on both tracks: the camera starts RTP timestamps at 0 → audio and video in sync.
- Depacketized (RFC 6184 / 7798 / 3640) and muxed into MPEG-TS (H.265 0x24, H.264 0x1B, AAC ADTS 0x0F).
- SD files: they arrive **in real time**. `Scale` is ignored and with `Speed` the camera sends nothing.
  When the file ends it stops sending **without closing** the connection → end detected by timeout.
- Recordings use the **camera's local time**: search ranges must be computed in its time zone,
  not the PC's.

---

## 4. What does NOT work (or hasn't been achieved) on this firmware

- HTTP/CGI (port 80): no response except ONVIF and `/onvifsnapshot/...`. `SupportCGICfg: false`.
- The ONVIF snapshot uses digest with `qop=auth`; `urllib`'s digest handler triggers `400 Bad Request` on
  the 16.R/17.R firmwares → `onvif.http_get_digest` does it by hand.
- `fileManager`/`FileManager.downloadFile|downloadPiece`: exist but return `internal error` with
  every parameter set tried → download recordings via RTSP.
- `log.startFind`: `internal error` with the conditions tried.
- `snapManager.snapshot` returns `true` but not the path → snapshots via RTSP.
