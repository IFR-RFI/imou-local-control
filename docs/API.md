# API map (IPC-F42-D, firmware 2.800.0000000.18.R)

Obtained with `<service>.listMethod` and by testing reads. ✅ = tested and works,
❌ = returns an error, — = not tested. ⚠ = dangerous (can brick the camera or erase data;
`imou call` blocks it).

## Services and methods

| Service | Methods |
|---|---|
| magicBox | getDeviceType ✅, getDeviceClass ✅, getSoftwareVersion ✅, getHardwareVersion ✅, getSerialNo ✅, getProductDefinition ✅, getSystemInfoNew ✅, getOSInfo ✅, getVendor ✅, getMarketArea ✅, getTracingCode ✅, getBootParameter ✅, getOtpInfo ✅, getAntiFallBackCaps ✅, getWorkModeCaps ✅, reboot —, shutdown ⚠, resetSystem ⚠, setBootParams ⚠, setOtpInfo ⚠, setAntiFallBackInfo ⚠, setTracingCode ⚠ |
| global | getCurrentTime ✅, setCurrentTime —, keepAlive ✅, logout ✅ |
| configManager | getConfig ✅, setConfig ✅, getDefault —, getMemberNames ✅, setTemporaryConfig —, restoreTemporaryConfig —, exportPackConfig —, restore ⚠, restoreExcept ⚠, deleteConfig ⚠, importPackConfig ⚠ |
| userManager | getCaps ✅, getAuthorityList ✅, getUserInfoAll ✅, getGroupInfoAll ✅, getActiveUserInfoAll ✅, getUserNum, getUserInfo, getGroupInfo, getUserInfoByPage, addUser, modifyUser, modifyPassword, addGroup, modifyGroup, deleteUser ⚠, deleteGroup ⚠ |
| netApp | getNetInterfaces ✅, scanWLanDevices ✅ (`{"Name":"wlan0","SSID":""}`), getDevApInfo ✅ (RSSI), sendTestMail — |
| storage | getDeviceAllInfo ✅, getDeviceNames ✅, getCaps ✅, getDirectoryPaths ❌ |
| devStorage (instance) | getDeviceInfo —, eject —, formatPatition ⚠ |
| devVideoInput | getCaps ✅, getCapsEx ✅, getVideoInStatus ✅, getFocusStatus, autoFocus, adjustFocus, forceInfraredLight — |
| devVideoDetect | getCaps ✅, attachMotionData/detachMotionData — |
| encode | getCaps ✅, getSmartCaps ✅, getConfigCaps ❌ |
| devAudioInput / devAudioOutput | getCaps ✅ / closePlayAlg — |
| snapManager | getCaps ✅, snapshot ✅ (does not return a path), attachFileProc — |
| mediaFileFind (instance via `factory.create`) | findFile ✅, findNextFile ✅, close ✅, destroy ✅ |
| eventManager (instance) | attach ✅, detach ✅, getCaps ✅, getEventIndexes ✅, notify, getEventData… |
| log (instance) | getCaps ✅, startFind ❌, getCount, doFind, doSeekFind, stopFind, clear ⚠ |
| recordManager | getCaps ✅, start/stop — |
| alarm | getInState ✅, getAlarmCaps ✅ |
| upgrader | getState ✅, getUpdateSerial ✅, prepare/appendData/execute ⚠ (firmware) |
| CloudUpgrader | getAutoCheck ✅, getState ✅, check —, execute ⚠ |
| Security | getEncryptInfo ✅, modifyPasswordPlain, addUserPlain |
| PasswdFind | getContact ✅, getDescript ❌, checkAuthCode, resetPassword, setContact |
| DevInit | getStatus ✅, account ✅ (via DHIP), access, getCurrentTime, setCurrentTime |
| FileManager (instance) | downloadFile ❌, downloadPiece ❌, uploadFile, preUploadFile |
| system | listMethod ✅, getCaps ✅, multiSec, attachSec, detachSec |

## Configuration sections (52)

Network: `Network` `WLan` `AccessPoint` `DVRIP` `RTSP` `Web` `Multicast` `AccessFilter` `DeviceDiscovery` `Telnet` `Email` `NAS`
Time: `NTP` (`TimeZone` = index: 0 → GMT+0, 1 → GMT+1, … 13 → GMT+8) `Locales` (DST)
Video: `Encode` `EncodeEncrypt` `SmartEncode` `VideoInOptions` `VideoInMode` `VideoColor` `VideoInDayNight`
`VideoInSharpness` `VideoInDenoise` `VideoImageControl` (Mirror/Flip/Rotate90) `VideoWidget` (OSD) `ChannelTitle` `VideoStandard`
Light: `Lighting` `LightingScheme` (InfraredMode…)
Detection: `MotionDetect` `SmartMotionDetect` (Human/Vehicle) `AudioDetect`
Recording: `RecordMode` `Record` `RecordStoragePoint` `Snap` `MediaGlobal` (OverWrite) `StorageGroup`
Alerts: `LoginFailureAlarm` `NetAbort` `IPConflict` `StorageNotExist` `StorageFailure` `StorageLowSpace`
Audio: `AudioInput` `AudioInputVolume` `AudioOutputVolume`
Cloud / platforms: `VSP_PaaS` (Imou/Lechange cloud) `T2UServer` (P2P) `VSP_GAYS` (GB28181) `VSP_CGI`
System: `General` (login lockout) `AutoMaintain` (scheduled reboot)

`TimeSection`: per-weekday list of 6 slots `"MÁSCARA HH:MM:SS-HH:MM:SS"` (MÁSCARA = mask); the mask is
recording/event-type bits (on this camera `393222` = 0x60006 in `Record` and `Snap`).

## Device facts

- Fullhan **FH8852** SoC, Linux, "HummingBird" platform, RTC present.
- Anti-rollback via **OTP** (`getAntiFallBackCaps → {"Type":"OTP"}`, `publicKeySHA` written):
  firmware is most likely signed → arbitrary firmware cannot be installed through `upgrader`.
- Imou cloud (`VSP_PaaS`) and P2P (`T2UServer`) disabled as long as the camera is not paired with the app.
- `ConfigBackupFilelist.VersionType: Encrypt` → `exportPackConfig` output is encrypted.
- WiFi button: double press → `SoftAPV2` (access point mode for pairing).

## On-screen text (OSD) and Imou logo

- The "imou" logo in the bottom-right corner is the **common OSD**: `VideoWidget[0].CommonOsdEnable`
  (`magicBox.getProductDefinition` → `ForceCommonOsd: 1`, `CommonOSDCount: 1`). Setting it to `false` removes it.
- The same corner holds the **channel title**: text in `ChannelTitle[0].Name` and visibility in
  `VideoWidget[0].ChannelTitle.EncodeBlend` (recording/RTSP) and `.PreviewBlend`.
- Date and time: `VideoWidget[0].TimeTitle.EncodeBlend`.
- The ONVIF snapshot from the IPC-F42 (SSC327DE, 16.R) comes out **without** overlays (no date, no logo); on the IPC-F42-D
  they are present.
- `imou osd --name "Garden"` does all of this, taking a backup first.

## Time: zone, daylight saving time and NTP

- `global.setCurrentTime` expects the camera's **local** time.
- `Locales.DSTStart/DSTEnd`: `Month`, `Week` (-1 = last, 1..5 = n-th; 0 = fixed date with `Day` = day of the
  month), `Day` (day of the week, 0 = Sunday), `Hour`, `Minute`. The Imou app sets `Week -1, Day 0`, months 3 and 10,
  but at 0:00; the official EU times are 2:00 (start) and 3:00 (end). `dvrip.dst_active()` evaluates the rules.
- **No battery-backed clock**: after a reboot, the time is `2000-01-01 01:00`. With local NTP (`NTP.Address` = router)
  it is corrected in under a minute (verified).

## Motion detection zones

- `devVideoDetect.getCaps`: grid of `MotionColumns` 22 × `MotionRows` 18, `MotionDetectWindow` 4 zones,
  `SmartMotion.SmartType: ["Human"]`.
- `MotionDetect[0].MotionDetectWindow[i]`: `Region` = 18 integers (one per row), 22-bit mask
  (4194303 = full row); `Sensitive` 0-100; `Threshold` (% of area); `Window` in 0-8191 coordinates.
  Bit order: bit 0 = left column per the Dahua convention — **still to be verified** with real motion.
- `devVideoDetect.factory.instance {"channel":0}` + `attachMotionData {}` are accepted, but without motion no
  notification arrives (tested for 15 s).
- The web UI has an editor at `/zones`.

## Events (`eventManager`)

`eventManager.factory.instance` → `eventManager.attach {"codes":["All"]}`; notifications arrive as
`{"SID", "eventList":[{"Code","Action","Index","Data":{"LocaleTime","UTC","Name"}}]}`. Observed with a person
walking by (IPC-F42, 2026-12-08):

| Code | What it is |
|---|---|
| `VideoMotion` Start/Stop | motion in the `MotionDetect` zones |
| `SmartMotionHuman` Start/Stop | smart person detection (~10 s after the motion) |

`imou watch DIR` subscribes to all cameras and saves a snapshot + log entry on each `Start`.

## PTZ (motorized cameras)

**Tested** on IPC-A43 (fw 19.R) and IPC-A22E (fw 13.R, Lechange):

| | IPC-A43 | IPC-A22E |
|---|---|---|
| `ptz.listMethod` | start, stop, getCurrentProtocolCaps, factory.instance, moveAbsolutely, moveContinuously, stopMove, getStatus | same without getStatus |
| Position | `getStatus` → `Position "giro,incl,zoom"` (pan,tilt,zoom; tenths of a degree), `MoveStatus` | not available |
| Presets | (section `PtzPreset` returns an error) | section `PtzPreset`: 8 × `{Name, Enable, Position}`; caps `PresetMax 25` |
| Move | `ptz.start/stop {code: Left…, arg2: velocidad}` (velocidad = speed) ✔ | ✔ |
| Absolute | `ptz.moveAbsolutely {"position":[x,y,0],"speed":[1,1,1]}` with `x = 1 − décimas/1800` (décimas = tenths of a degree) ✔ | — |

`getCurrentProtocolCaps` (A22E): `Pan/Tile/Preset/MoveAbsolutely true`, `Zoom/Focus/Iris false`,
`PanSpeedMax 255`, `PresetMax 25`, `TourMax 8`.

Earlier notes (before having a PTZ):

- **ONVIF** `/onvif/ptz_service`: fixed cameras also expose a `PTZ000` node (speeds -1..1,
  `MaximumNumberOfPresets 0`, no zoom or "home"), profile `Profile000`. `GetStatus` responds; `Stop` gives
  "profile token does not reference a PTZ configuration"; `GetPresets` "not implemented". It was useful to validate the
  format. According to Home Assistant users, Imou PTZ cameras move with `ContinuousMove`, but their ONVIF presets
  don't work.
- **Dahua** (DVRIP): `ptz.factory.instance`, `ptz.start`/`ptz.stop` `{"code","arg1","arg2","arg3","arg4"}`,
  `ptz.getPresets` → `{"presets":[{"Index","Name"}]}`, `ptz.getStatus` → `{"status":{"Postion",...}}`
  (source: ipcmanview library). Codes per the Dahua HTTP API: `Up Down Left Right LeftUp RightUp LeftDown
  RightDown ZoomTele ZoomWide GotoPreset SetPreset` (speed 1-8 in `arg2`; preset number in `arg2`).
  Fixed cameras do not have the `ptz` service.
- `imoulocal/ptz.py` picks Dahua if the camera advertises `ptz.listMethod`; otherwise ONVIF.

## Image, video and masks

- Image: there are 3 profiles (day, night, normal) in `VideoColor[0][i]`, `VideoInSharpness[0][i]`,
  `VideoInDayNight[0][i]`, `VideoInBacklight[0][i]`; `VideoInMode` (`Mode 0`, `Config [0]`) indicates profile 0 is in use.
  Day/night `Mode`: `Brightness` (automatic), `Color`, `BlackWhite`. Backlight: `Off`, `Backlight`,
  `GlareInhibition`, `WideDynamic`.
- Video: `Encode[0].MainFormat[0..3]` (normal, motion, alarm…; the app keeps them identical) and
  `ExtraFormat[0..2]`. `encode.getConfigCaps` gives `internal error`; valid resolutions are in
  `magicBox.getProductDefinition` → `EncodingResolutionLimit` (main `2560x1440, 1080P, 1_3M, 720P`;
  sub `VGA, 640x360, QVGA`) and `MaxMainStreamBitrate` (4096). `StreamSourceEncode` shows how the app presents it:
  "4MP" or "1080P". The app may leave a 4 MP camera recording at 1080P.
- Privacy masks: `VideoWidget[0].Covers[0..3]`, `Rect` in 0-8191 and `EncodeBlend`/`PreviewBlend`.
- The web UI (`/image`, `/masks`) validates against these values, takes a backup and re-reads after saving.

## Recording, sound, maintenance, FTP and security

| Section | Fields | Notes |
|---|---|---|
| `RecordMode[0]` | `Mode` 0 = per schedule, 1 = always (manual), 2 = disabled | semantics per the Dahua API |
| `Record[0]` | `TimeSection` 8 days × 6 slots `"MÁSCARA HH:MM:SS-HH:MM:SS"` (MÁSCARA = mask), `PreRecord` | mask: bit 0 continuous, bit 1 detection, bit 2 alarm; +16 sub stream. Factory/app default: `393222` = 0x60006 (detection only) |
| `MotionDetect[0].EventHandler` | `RecordEnable`, `RecordLatch` (s after the motion), `SnapshotEnable` | |
| `SmartEncode[0]` | `Enable` (H.265+) | conflicts in `ProductDefinition.SmartEncodeConflict` |
| `AudioDetect[0]` | `Enable`, `AnomalyDetect` + `AnomalySensitive`, `MutationDetect` + `MutationThreold` (sic) | events `AudioAnomaly`/`AudioMutation` (Dahua names, unverified) |
| `AudioInputVolume`, `AudioOutputVolume` | `[0-100]` | |
| `AutoMaintain` | `AutoRebootEnable`, `AutoRebootDay` (-1 never, 0-6 Sun-Sat, 7 daily), `Hour`, `Minute` | days per the Dahua API |
| `StorageLowSpace` (`LowerLimit` %), `StorageFailure`, `StorageNotExist`, `NetAbort`, `IPConflict`, `LoginFailureAlarm` | `Enable` | generate events |
| `NAS[0]` (FTP) | `Enable`, `Address`, `Port`, `UserName`, `Password`, `Directory` | `NAS[1]` iSCSI, `NAS[2]` NFS |
| `RecordStoragePoint[0]` | `{TimingRecord, VideoDetectRecord, AlarmRecord, …SnapShot}.{Local, FTP, …}` | what gets uploaded |
| `AccessFilter` | `Enable`, `Type: TrustList`, `TrustList`, `TrustEnable` | the web UI won't enable it without your own IP |
| `Multicast.RTP[*].Enable`, `Telnet.Enable` | | multicast enabled by default (224.1.2.4) |
| `Email` | SMTP server, recipients | `netApp.sendTestMail`; requires a reachable SMTP server (not implemented in the web UI) |

- **`setConfig NAS` returns `result: false` with no error** on the IPC-F42-D (fw 18.R), even when resending the table
  unchanged: FTP upload cannot be configured this way. The other sections in the table do accept writes.
- There is no method to test FTP (`SupportFtpTest` is in the product definition but the method was not found).
- With several sessions open at once (e.g. `imou watch` + the web UI), `getConfig` sometimes fails with
  `Authority:check failure` (285278249): it is transient, `dvrip.Client` retries.

## Other capabilities reviewed

| What | Result |
|---|---|
| Scheduled snapshots to SD (`Snap`) | `snapManager.getCaps` → `SupportSnapSchedule: false`: **not supported** (use `imou timelapse`) |
| Auto-tracking (`IntelliTracker` in the product definition) | no configuration section on fixed cameras; it's a PTZ feature |
| Encrypted login (`DVRIP_TLS`) | the `DVRIP` section has no TLS port (`TCPPort 37777`, `UDPPort 37778`, `MaxConnections 10`); not implemented |
| `VSP_GAYS` | GB28181 protocol (Chinese national video surveillance standard), disabled |
| Advanced image | `VideoInExposure` (`Compensation`, `AntiFlicker`, `GainMax`…), `VideoInWhiteBalance` (`Mode`, gains), `VideoInDenoise` (`2DLevel`, `3DAutoType.AutoLevel`) — profile 0 |
| Light and siren on detection | `MotionDetect/SmartMotionDetect[0].EventHandler.LightingLink{Enable, FilckerLightType, FilckerTimes, FilckerIntevalTime}` and `VoiceEnable` (untested on a camera with a spotlight) |
| Encrypted video | `EncodeEncrypt[0][0].EncryptEnable` (AES); regular players can no longer display the video |
