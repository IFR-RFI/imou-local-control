# What we learned about Imou cameras (no cloud, no apps)

A summary of everything discovered while controlling Imou cameras **locally only**, without the Imou Life app,
without ConfigTool and with their internet access blocked at the firewall. Protocol details are in
[`PROTOCOL.md`](PROTOCOL.md) and [`API.md`](API.md); firmware in [`FIRMWARE.md`](FIRMWARE.md).

Tested with IPC-F42-D (Fullhan FH8852, firmwares 2.800.0000000.17.R and .18.R), IPC-F42 and IPC-F42FE (SigmaStar
SSC327DE, 2.800.0000000.16.R) and the motorized IPC-A43 (2.800.0000000.19.R) and IPC-A22E (2.680.0000000.13.R,
"Lechange" brand). Everything described here was verified against real cameras unless stated otherwise.

---

## 1. What an Imou camera is on the inside

- Imou is a **Dahua** brand (`Vendor: LC`). They speak the same protocols as a professional Dahua, but with
  stripped-down firmware: **there is no admin web interface and no CGI**.
- Ports that matter:

  | Port | What for |
  |---|---|
  | UDP 37810 (multicast 239.255.255.251) | **DHIP**: discovery and setting the initial password |
  | TCP 37777 | **DVRIP**: login + JSON-RPC → *all* configuration |
  | TCP 554 | **RTSP**: live video, playback and microSD files |
  | TCP 80 | only **ONVIF** and a **JPEG snapshot**; any other path just hangs |

- Different models (different chip, different firmware) behave the same: a single program works for all of them.

## 2. Discovery and initialization (DHIP)

- Packet: 32-byte header + JSON **terminated by a null byte**. Without that `\0`, ConfigTool ignores the reply.
- `"uni": 1` makes the camera reply via unicast. Requests to a specific camera carry its `"mac"`.
- **The camera does not return errors**: if the request is malformed, it simply doesn't answer. And if it is
  sent bursts, it stops answering for a while → space out requests (~1 s).
- `Init & 3`: 1 = no password, 2 = initialized.
- Setting the password: `Security.getEncryptInfo` (RSA-2048 key) → `DevInit.account` with the text
  `{ "Mail" : "", "name" : "admin", "pwd" : "…" }\n` encrypted with **AES-128-ECB** (zero padding) and the AES
  key encrypted with RSA PKCS#1 v1.5, in hexadecimal. Exact format in `PROTOCOL.md`.
- **How it was figured out:** guessing the format didn't work (the camera stayed silent). It was solved by making
  the PC announce itself as a **fake uninitialized camera** (`tools/fake_cam.py`) with its own RSA key: ConfigTool
  sent it its request encrypted with that key, which could then be decrypted and read.
- **ConfigTool fails with masks other than /24** ("the camera is on another segment") and sends nothing.
  With /22 you have to temporarily set /24 on the PC. Our own tool doesn't have this problem.
- `192.168.1.108` is Dahua's **factory IP** and several cameras keep it at the same time as a secondary IP:
  always identify by **serial number**, never by that IP.
- With both cable and WiFi active the camera has two IPs and replies sometimes on one, sometimes on the other.
- **Not all of them always answer discovery**: the IPC-A43 almost never shows up even though DVRIP works. Store
  the cameras already seen (serial → IP) and try their port 37777 directly.

## 3. Login and calls (DVRIP, TCP 37777)

- Two-step login (realm + random → hash with MD5 and Dahua's "gen1"). Bytes 8–9 of the reply = code.
- **Lockout: 5 failed attempts → 300 s.** Try passwords one at a time.
- After that, JSON-RPC: `{"method","params","id","session"[,"object"]}`. Stateful services are created with
  `factory.instance`/`factory.create` and the returned number is used in `"object"`.
- `<service>.listMethod` lists each service's methods (there is no global listing).
- The camera accepts few sessions: **one connection at a time** and don't chain requests without pausing.
- With several sessions at once, `getConfig` sometimes fails with `Authority:check failure` (285278249) even
  though the password is correct: it is transient and retrying after 1–2 s is enough.

## 4. Configuration: read, change and don't break things

- `configManager.getConfig/setConfig {"name": …}`; `getDefault` gives the factory values.
- **Always back up before changing** and **re-read afterwards**: the camera sometimes **adjusts values on its own**
  when saving (e.g. it raised brightness levels from 0 to 100 in `Lighting_V2` and wouldn't let them go back to 0).
- Some sections are lists (`MotionDetect[0]`), others are objects (`Locales`): the path changes.
- Useful sections:

  | Section | What for |
  |---|---|
  | `NTP` | time zone (`TimeZone`, Dahua index: 1 = GMT+1) and time server |
  | `Locales` | daylight saving time |
  | `VideoWidget`, `ChannelTitle` | on-video text, logo |
  | `MotionDetect`, `SmartMotionDetect` | detection, zones, what to do on detection |
  | `Lighting_V2`, `LightingScheme` | infrared / white light |
  | `WLan` | WiFi |
  | `VSP_PaaS`, `T2UServer` | Imou cloud and P2P |
  | `MediaGlobal`, `Encode` | SD overwrite, video quality |

## 5. Time (more important than it seems)

- **They have no battery-backed clock**: after a reboot or power cut they start at **1-1-2000**.
- From the factory they use `time.windows.com`; with internet blocked they **never sync**. Solution: NTP against a
  local server (the router usually works). With that, the time is corrected in under a minute after boot.
- **With internet blocked and no reachable NTP server, they end up rebooting in a loop.** A local time source is
  not optional once the internet is cut; the most robust option is a router that answers every NTP request on
  the LAN (port-forward redirect). See [`BLOCKING.md`](BLOCKING.md).
- `global.setCurrentTime` expects the camera's **local** time, not UTC.
- From the factory they come set to **GMT+8** (`TimeZone 13`).
- Daylight saving time (`Locales`): `Week -1` = last week, `Day 0` = Sunday. EU: March 2:00 → October 3:00.
  The Imou app configures it at 0:00.
- Recordings and events use the camera's local time. **If the PC is in another zone (e.g. UTC), search
  intervals must be computed in the camera's time** or the latest recordings are missed.

## 6. Video

- RTSP: live `/cam/realmonitor?channel=1&subtype=0|1`; playback `/cam/playback?…&subtype=0&starttime=…`
  (**without `subtype=0` it returns 404**); SD files directly by their path (`/mnt/sd/…dav`).
- Main stream **H.265**, sub stream **H.264**, audio **AAC-LC 16 kHz**. Keyframe every 2 s.
- RTP timestamps start at 0 for both audio and video → they can be synced without RTCP.
- **No ffmpeg needed**: RTP can be depacketized and MPEG-TS written in pure Python (`imoulocal/rtsprec.py`).
- SD recordings **only arrive at real-time speed** (`Scale` is ignored; with `Speed` it stops sending).
  When a file ends it **doesn't close the connection**: the end is detected by silence.
- Download via `FileManager` exists but returns `internal error`: RTSP is the route that works.
- Snapshot: `http://IP/onvifsnapshot/media_service/snapshot?channel=1&subtype=0`, digest auth. **Always 640×480**
  (or 640×360), the resolution cannot be changed. On the IPC-F42 the snapshot comes **without overlays** (not even the date).
- Python's `urllib` digest causes **400 Bad Request** on older firmwares: it has to be done by hand.
- The IPC-A22E (firmware 2.680) **has no HTTP snapshot** (404): grab a frame from RTSP instead.
- RTSP sessions need a keepalive: send `GET_PARAMETER` about every 30 s or the camera drops the stream.
- ONVIF SOAP calls authenticate with **WS-Security** (`UsernameToken` with password digest, nonce and
  timestamp); the HTTP snapshot uses plain **HTTP digest** instead.
- The snapshots the camera takes on events (`Encode[0].SnapFormat`) are **1 fps at 640 px wide**.
- In RTP, **one AAC packet can carry several frames** with a single timestamp: each following frame
  is +1024 samples. Otherwise players warn about repeated timestamps.

## 7. On-image text and logo

- The "imou" logo is the **common OSD**: `VideoWidget[0].CommonOsdEnable = false` removes it.
- The **channel title** goes in the same corner: `ChannelTitle[0].Name` + `VideoWidget[0].ChannelTitle.EncodeBlend`.
  Useful for showing each camera's location.
- Firmware 2.680 (IPC-A22E) accepts `CommonOsdEnable = false` but **keeps showing the logo**.

## 8. Detection and events

- `eventManager.attach {"codes":["All"]}` → `VideoMotion` and `SmartMotionHuman` notifications with
  `Action: Start/Stop`. Person detection arrives ~10 s after the motion event.
- **Person detection runs on the camera itself** (`SmartMotionDetect`, "SMD"): pixel motion (`MotionDetect`)
  first, then an on-device classifier decides whether it is a person or a vehicle. `SmartMotionHuman` events
  keep arriving with the internet fully blocked, so no cloud is involved. Actions linked to `SmartMotionDetect`
  (e.g. the spotlight via `LightingLink`) fire only for people, not for any motion. Night reliability (IR, black
  and white image) not yet verified.
- Zones: **22 × 18** grid, 4 zones; each row is a 22-bit mask. Bit order follows the Dahua
  convention (bit 0 = left), **not yet verified** with real motion.
- `devVideoDetect.attachMotionData` is accepted, but without motion it sends nothing (still to be studied).

## 9. Lights and siren

- All of their firmwares declare white light, infrared, mixed light and siren, **whether or not the hardware
  exists**: the configuration doesn't tell you which camera has a spotlight.
- With `LightingScheme` set to `InfraredMode`, setting the white light to `Manual` doesn't turn it on. The other
  valid modes are still to be figured out.
- On detection: `EventHandler.LightingLink` (light/flashing) and `VoiceEnable` (siren). The app enables them; after a
  reset they are off. In `SmartMotionDetect` (people) `LightingLink` only has `Enable`.
- The one that does have a spotlight and siren (IPC-F42FE) ships with `LightingScheme: AIMode` and exposes `CoaxialControlIO.control`
  (manual light/siren activation, untested). Those without a spotlight ship with `InfraredMode`: the mode is the clue.
- `Lighting_V2` brightness is normalized by the camera: after a write, `PercentOfMaxBrightness` 0 for the
  infrared and mixed light went up to 100 in all three schemes, and the camera refuses to set it back to 0.
  Back up the section before experimenting with it.

## 9a. Per-model odds and ends

- **Clock**: the IPC-F42FE reports `hasRTC: true` (`magicBox.getSystemInfoNew`) and kept the right time when
  first powered on; the IPC-A22E reports `hasRTC: false` and booted at 2000-01-01. NTP is still needed on all of
  them. The A22E also reports `SyncTime.Strategy: "PerLogin"` (meaning not verified).
- **No microSD**: `storage.getDeviceAllInfo` returns `result: false` with no error instead of an empty list.
  `magicBox.getSystemInfo` returns `null` on the IPC-A43; `getSystemInfoNew` works on every model tested.
- **Light/siren camera (IPC-F42FE)**: `FloodLightMode` and `AlarmOut` exist as names but `getConfig` fails
  (`268959743`, "Unknown error"), so manual control does not go through them; `CoaxialControlIO.getCaps` /
  `.control` and `alarm.getAlarmCaps`/`getOutState` are the candidates (not tested).
- **PTZ tours** (`PtzTour`, IPC-A22E): one tour with 8 entries `[preset, dwell, speed]`-like triples
  (`[-1, 5, 1]` = empty); `ptz.getCurrentProtocolCaps` reports `TourMax 8`. Not tested.
- Some sections return `result: true` with a `null` table (e.g. `Ptz`, `PtzAutoMovement`, `IntelliTracker` on
  the A22E): treat that as "not supported", not as an empty configuration.

## 9b. What they don't have

- **Uptime**: there is no way to know how long a camera has been running (`magicBox.getUpTime` →
  "InterfaceNotFound"; `getSystemInfoNew` does not include it), so reboots cannot be detected directly.
- **IPv6** is disabled from the factory (`IPv6.Enable: false`); the section carries a placeholder global address
  and DNS servers (`2001:250:…`, `2001:da8:…`) that are never used.
- **Scheduled snapshots** to the SD: `snapManager.getCaps` → `SupportSnapSchedule: false` (even though the `Snap` section exists).
- **Encrypted login**: the `DVRIP` section has no TLS port.
- **FTP and email**: although the sections exist, the firmware **rejects `setConfig NAS`** (FTP) and, with
  email enabled and real detections, it **never connects** to the SMTP server. `netApp.sendTestMail` returns false.
  For cloud-free alerts, the route that works is listening for events (`imou watch`).

## 9c. Motorized cameras (PTZ)

- They are controlled over DVRIP (`ptz.*`), no ONVIF needed. **Each model has a different subset**: check
  `ptz.listMethod` and `ptz.getCurrentProtocolCaps` (speed limits, number of presets, whether there is zoom).
- `ptz.start`/`ptz.stop` with `code` (`Left`, `Up`…) and speed in `arg2`: move for a while and stop.
  It is **approximate**: going and coming back for the same time leaves the camera a few degrees off.
- `ptz.getStatus` (IPC-A43) → `Position "1771,0,0"` = pan and tilt in **tenths of a degree**.
- `ptz.moveAbsolutely {"position":[x,y,z]}` uses **normalized** coordinates, not degrees: measured, pan
  `x = 1 − tenths/1800` (from −1 to 1). Out-of-range values give no error: it goes to one end.
  `ptz.start` with `PositionABS` is accepted but does nothing.
- The IPC-A22E has neither `getStatus` nor `getPresets`: its saved positions are in the `PtzPreset` configuration
  (`Name`, `Enable`, `Position`). `LeLensMask` is the "privacy mode" (lens hidden).
- With marginal WiFi, a command can time out midway: always check the final position.

## 10. Cloud and app

- **The Imou app re-initializes the camera** it binds to and enables the cloud: for local use, don't bind it.
- Set `VSP_PaaS.Enable` (cloud) and `T2UServer.Enable` (P2P) to `false`; also block their outbound traffic at the firewall.
- **Turning the cloud off does not silence them.** With both switches off, the cameras still look up
  `devaccess.easy4ipcloud.com` every 30 minutes and connect to it (`47.x.x.x`, TCP 10080/48800), and some
  connect to **hard-coded IPs** without any DNS lookup (TCP 15301, UDP 8802, TCP 80). The factory NTP server is
  `time.windows.com` (every 10 min until NTP is pointed at a local server). Only a firewall rule stops all of it:
  see [`BLOCKING.md`](BLOCKING.md).
- A camera with cable and WiFi both connected uses both interfaces, each with its own MAC, and can reach the
  internet through either: block both (see [`BLOCKING.md`](BLOCKING.md)).

## 11. Firmware

- **Signed** firmware with anti-rollback protection burned into OTP: you can't install a custom firmware
  "with a web UI" through normal channels. Summary and sources in `FIRMWARE.md`.
- Methods that must **never** be called lightly: reset, `upgrader.*`, boot parameters, OTP,
  formatting the SD, deleting users/configuration. The CLI blocks them.

## 12. Lessons on method

1. **Observing real traffic** (or impersonating the device) beats guessing formats.
2. The camera **stays silent** on errors: if it doesn't respond, the fault is usually the format, not the network.
3. **One request at a time**, with pauses. Bursts lock it up temporarily.
4. **Back up → change → re-read → compare.** And warn if the camera modifies something on its own.
5. Identify cameras by **serial number**.
6. Test on the least critical camera first.
7. Check the time zone on **both** sides (PC and camera) for anything involving dates.
8. Before hunting for a bug in the camera, rule out the tool (the `urllib` digest was behind the 400).
9. **What the configuration offers doesn't mean it works**: FTP and email exist and do nothing. Test for
   real, with a guaranteed restore at the end (back up → change → test → restore → compare).
10. When moving a PTZ, **note the initial position** so you can return to it exactly.

## 13. Security

- Use a different password for each camera, and different from the WiFi one.
- Don't expose ports 37777/554/80 to the internet. The `imoulocal` web UI listens only on `127.0.0.1` by default.
- Don't share traffic captures or fake-camera logs: they may contain decrypted passwords.
