# Imou IPC-S6D-3M0WEB (Bulb Cam 2C) — firmware 2.802.0000000.1.R

Notes from a LAN-only test (no Imou cloud account or token used), December 2026.
This is newer consumer firmware (build 2026-07-20) and differs from the 2.800 notes in
several ways. All items below were observed on the camera unless marked otherwise.

## Identity

| Item | Value |
|---|---|
| DeviceType | `IPC-S6D-3M0WEB` (marketed as Imou Bulb Cam 2C) |
| Vendor | `LC` |
| Version | `2.802.0000000.1.R`, BuildDate `2026-07-20` |
| Hardware | `1.50` |
| WebVersion | `V2.4` |
| SecurityBaseLineVersion | `V2.1` |
| Form factor | pan/tilt indoor bulb camera, built-in spotlight and speaker/siren |
| OS / platform | `magicBox.getOSInfo`: `Type: Linux`, `Platform: HummingBird` |
| Internal product name | `IPC-GS6DP-3M0WEB-imou` (`Device` in the product definition) |
| SoC | **not reported over DVRIP on this firmware** — see below |
| RTC | `hasRTC: true`, `SyncTime.Strategy: None` |

### SoC (not confirmed)

`magicBox.getSystemInfoNew` returns only identity/RTC fields on this firmware (no chip field), `getOSInfo`
reports only `Linux` / `HummingBird`, and ONVIF `GetDeviceInformation` gives `HardwareId: 1.50`.
Circumstantial evidence points to **SigmaStar**:

- The firmware product name is `IPC-GS6DP-3M0WEB-imou`, and Imou's SD-card firmware table groups
  `IPC-S6DP-5M0WEB` / `IPC-S6DP-3M0WEB` under the `Consumer-Zi-Kant_SSV6355` package
  (`SSV6355` is a SigmaStar Wi-Fi 6 companion).
- The IPC-S6DP-5M0WEB teardown reports SigmaStar **SSC377** (Infinity6C) with an SSV6358 Wi-Fi part.

So an SSC377-family SigmaStar is likely, especially for the Wi-Fi 6 version, but it is **not verified**
for IPC-S6D-3M0WEB; confirming it needs a teardown or UART/root access (`/proc/cpuinfo`,
`/sys/devices/soc0/soc_id`).

## Ports and what they answer

| Surface | Port | Result |
|---|---|---|
| DHIP discovery | UDP 37810 | works, unicast to the camera or multicast `239.255.255.251`; `Init` low bits `2` = initialized |
| ONVIF / snapshot | TCP 80 | ONVIF works (`/onvif/device_service`, snapshot); `/`, `/RPC2_Login`, `/RPC2`, `/cgi-bin/...` time out — **no HTTP RPC2 or CGI** |
| RTSP | TCP 554 | live, `/cam/playback` and direct `/mnt/sd/...` files all work (details below) |
| DVRIP | TCP 37777 | classic binary login + JSON-RPC works |
| DHHTTP / XAV | TCP 8086 | `PLAY /live/visualtalk.xav` works; `PLAY /vod/playback.xav` returns 500 |
| RPC2 (TCP 5000) | — | closed |

DHIP `client.notifyDevInfo` returns the usual fields: `DeviceType`, `SerialNo`, `Version`,
`Vendor`, `Init`, `HttpPort`, `Port` (37777), `IPv4Address`, `MachineName`, etc.

The ONVIF HTTP digest realm is `Login to <serial>`, while the RTSP and DVRIP realm is
`Login to <16 hex chars>` (not the serial). The camera password is `admin` + the device
password; no `proto=Onvif` query flag is needed for RTSP on this firmware (see below).

## RTSP (port 554)

| Use | URL / result |
|---|---|
| Live main | `rtsp://IP:554/cam/realmonitor?channel=1&subtype=0` — H.264, 2304×1296, 15 fps; AAC 16 kHz mono |
| Live sub | `rtsp://IP:554/cam/realmonitor?channel=1&subtype=1` — AAC 16 kHz mono |
| Playback by time | `rtsp://IP:554/cam/playback?channel=1&subtype=0&starttime=YYYY_MM_DD_HH_MM_SS&endtime=...` — DESCRIBE 200, streams 640×352 H.264 @ 15 fps + AAC |
| SD file | `rtsp://IP:554/mnt/sd/YYYY-MM-DD/001/dav/HH/HH.MM.SS-HH.MM.SS[R][0@0][0].dav` — DESCRIBE 200 |

Notes:

- Unlike the other tested models, live and playback URLs return 200 **without**
  `&unicast=true&proto=Onvif`; plain digest auth was sufficient.
- Playback and direct SD-file streams run at real-time speed.
- The ONVIF snapshot is a 640×352 JPEG (`http://IP/onvifsnapshot/media_service/snapshot?channel=1&subtype=0`).

## Storage, recording and encoding

- microSD: 15.66 GB total, 11.59 GB used, mounted read/write at `/mnt/sd`.
- `Record[0]`: `Stream: 1` (records the extra/sub stream by default), `PreRecord: 2`;
  `TimeSection` is `393223 00:00:00-23:59:59` on all seven days.
- `RecordMode[0].Mode: 0`.
- `Encode[0]`:
  - `MainFormat[0]`: H.264, 2304×1296, 15 fps, GOP 30, 1536 kbps CBR, Profile Main
  - `ExtraFormat[0]`: H.264, 640×480, 15 fps, GOP 30, 512 kbps CBR, Profile Main
- `mediaFileFind` lists 5-minute clips, about 21.3 MB each, e.g.
  `/mnt/sd/2026-12-16/001/dav/15/15.00.00-15.05.00[R][0@0][0].dav`.
- Passing an `Events` filter (`SmartMotionHuman`) to `mediaFileFind.findFile` was accepted
  but returned ordinary continuous clips; event tagging was not observed in the list.
- The camera's own HTTP snapshot and playback/SD-file RTSP streams are 640×352, matching
  the low-resolution recording stream.

## Configuration sections

- `config list` returned 39 sections on this firmware.
- `Lighting_V2` and `LightGlobal` are readable via `configManager.getConfig` even though
  `config list` did not return them in a run (the list is built from successful reads;
  retry after a pause if a section is missing).
- `VSP_PaaS` is absent, so `imou cloud status` / `cloud off` fail with `268959743`
  (`Unknown error`). `T2UServer` is present.
- `configManager.getMemberNames` returns `internal error`.
- `LeLensMask`, `AELensMask`, `LensMask`, `PrivacyMode`, `Ptz`, `PtzPreset` are not
  readable (`getConfig` error `268959743`).
- NTP is disabled by default (`Enable: false`, `Address: clock.isc.org`),
  `TimeZone: 10` (GMT+6), DST off. The camera has an RTC.

## White light (spotlight) — working local recipe

`magicBox.getProductDefinition` reports:

- `LightingControl`: `Support: true`, `FullColor: false`,
  `LightTypeComplex: ["InfraredLight", "WhiteLight"]`
- `LightGlobal`: `Support: true` (the status LED, not the spotlight)
- `ComWhiteLightLum: 100`

`CoaxialControlIO.getCaps`:

```json
{"SupportControlLight": 1, "SupportControlFullcolorLight": 1, "SupportControlSpeaker": 1}
```

`Lighting_V2` shape is `[channel][profile][light]`:

- 1 channel × 3 profiles × 3 lights: `InfraredLight`, `WhiteLight`, `AIMixLight`
- Boot state: all `Mode: Auto`; `WhiteLight` has `PercentOfMaxBrightness: 100` and
  `MiddleLight: [{"Angle": 50, "Light": 50}]`
- Changing just the `WhiteLight` row's `Mode` to `Manual`, `PercentOfMaxBrightness` to
  `100`, and `MiddleLight[0].Light` to `100` was accepted and read back.
- After that, `CoaxialControlIO.control` with
  `{"channel":0,"info":[{"Type":1,"IO":1,"TriggerMode":2}]}` returned `result: true`
  and the spotlight visibly turned on (confirmed visually; ONVIF snapshot brightness rose).
- Sending the same `CoaxialControlIO.control` ON while the white emitter was still in
  `Auto` also returned `result: true` but did **not** light the lamp. Prime the emitter
  first, then trigger.
- To turn off: `{"channel":0,"info":[{"Type":1,"IO":2,"TriggerMode":2}]}`. Restoring
  `Lighting_V2` to its boot state (`Mode: Auto`, `MiddleLight.Light: 50`) also returns
  everything to stock. Leaving the emitter in `Manual` makes the light a one-call toggle
  (`IO=1` / `IO=2`).
- This works while `LightingScheme` remains `InfraredMode`; switching the scheme is not
  necessary.
- `CoaxialControlIO.getStatus` is `InterfaceNotFound`; use `getCaps` (and visual
  inspection) instead.

`LightingScheme` quirks:

- The table is double-wrapped in `getConfig`: `params.table = {"table": [...]}`.
- It has 3 profiles; boot/current value was `InfraredMode`; `getDefault` returned `AIMode`.
- `configManager.setConfig` for `LightingScheme` returned `268959743`
  (`Unknown error`) for a flat list, a `{"table": [...]}` wrapper, and a
  `[[...]]` channel-wrapped list. It appears read-only over DVRIP on this firmware.
- White-light control works without writing it (see the recipe above).

## Two-way audio

- Camera → client audio is in both live RTSP streams: AAC, 16000 Hz, mono.
- Client → camera works over direct LAN port 8086 using the DHHTTP/XAV
  `visualtalk.xav` endpoint (no P2P/cloud needed):

  - `PLAY /live/visualtalk.xav?...` with digest auth (the visualtalk password digest
    scheme documented in the `imou-life` project).
  - `Cseq 0` (SDP offer) → `200 OK`; `Cseq 1` → `200 OK`; `Cseq 2` (talk channel) →
    `200 OK`.
  - Audio is sent as DHAV frames interleaved on track 5 (`0x24` framing); AAC/ADTS at
    16 kHz worked on this model (a short TTS message was audible on the camera speaker).
- `PLAY /vod/playback.xav?...` on port 8086 returns `500` after digest auth on this
  firmware, so the fast bulk SD export path (used by `Imou-LAN-Exporter` on other
  models) does not work here; use RTSP playback/SD-file URLs instead.

## Privacy mode (physical lens cover) — cloud-only on this firmware

- The camera physically has the feature (the Bulb Cam 2C flips its lens into the housing),
  but the local interfaces do not expose it:
  - Product definition: `LensMaskCaps: {"Support": true}` but
    `SupportLensMasking: false`.
  - `LeLensMask` and `AELensMask` are absent over DVRIP; both `getConfig` and
    `setConfig` return `268959743`. No privacy-related service or method exists on
    DVRIP, and `ptz` only exposes movement methods.
  - `VideoWidget[0].Covers[0..3]` are the four software privacy-mask rectangles; all were
    disabled (`Rect: [0,0,0,0]`, `EncodeBlend`/`PreviewBlend: false`). These blank part
    of the image; they are not the physical lens cover.
- Imou Life 10.9.0 (APK) implements the Privacy Mode tile as an IoT property:
  `HomeDeviceInfo.HomeDeviceProperty.closeCamera` is sent with `IotManager`
  (`setPropertiesByRefs` / `setProperties`). That is an authenticated cloud IoT request;
  the phone does not send a local command.
- The Open Platform exposes the same thing as `privacy.cover.enabled` and the legacy
  `setDeviceCameraStatus` call with `enableType: "closeCamera"`; the camera reports the
  resulting `closeCamera` / `openCamera` events.
- Consequence: the physical lens cover cannot be triggered through DVRIP/RTSP/ONVIF/8086
  on this firmware. A local "hide the lens" needs either the cloud path or a separate
  cloud/device-channel reverse-engineering effort; local approximations (disable
  recording/detection and move the camera with PTZ) are not the real shutter.

## PTZ

- `ptz.listMethod`: `start`, `stop`, `getCurrentProtocolCaps`, `factory.instance`,
  `moveAbsolutely`, `moveContinuously`, `stopMove`, `listMethod`.
- `ptz.getCurrentProtocolCaps`: `Name: DH-SD1`, `Pan: true`, `Tile: true`,
  `Zoom: true`, `MoveAbsolutely: true`, `Preset: true`, `Tour: true`,
  `PresetMax: 25`, `TourMax: 8`, `AutoPan: false`, `AutoScan: false`, `Aux: false`,
  `Focus/Iris/Light: false`, `PtzMotionRange` horizontal 0–360 / vertical 0–90,
  `UnSupportDirections`: `LEFTUP`, `RIGHTUP`, `LEFTDOWN`, `RIGHTDOWN`.
- `ptz.getStatus` is `InterfaceNotFound`; `imou ptz presets` returned `[]` and
  `PtzPreset` as a config section is not readable. Movement was not exercised in this
  test; treat the protocol caps as advertised, not verified.
- `magicBox.getProductDefinition` also lists `PtzUnSupportDirections`:
  `LEFTUP`, `RIGHTUP`, `LEFTDOWN`, `RIGHTDOWN` (no diagonal moves).

## Detection and events

- `eventManager.attach {"codes":["All"]}` succeeds (returns an `SID`).
- `SmartMotionDetect[0]`: `Enable: true`, `Sensitivity: "High"`,
  `ObjectTypes.Human: true`, event-handler light/siren links off.
- No `VideoMotion` / `SmartMotionHuman` notification was observed during a short (≈20 s)
  test with no known motion; event delivery over DVRIP was therefore not verified on
  this model.
- The product definition also lists `AudioFileManager` / `SirenFileManager` (`alarm1.aac`)
  and audio detection; not exercised.

## Open questions / not tested

- Exact SoC model (only circumstantial SigmaStar/SSC377 evidence; see above).
- Actual PTZ movement, `moveAbsolutely`, rebuilt presets.
- Event delivery (`VideoMotion`, `SmartMotionHuman`) with a real trigger.
- Manual siren / speaker-file playback.
- `configManager.setConfig` for `LightingScheme` through a different transport.
- Anything under DVRIP `FileManager` on this firmware.
