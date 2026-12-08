# To do

## To investigate
- [ ] Valid names for `LightingScheme.LightingMode` (only `InfraredMode` is known) to control the white light.
- [ ] Triggering the siren manually (only `SirenFileManager` shows up in the product definition).
- [ ] Verify the bit order of the motion zones (`/zones` in the web UI).
- [ ] What `devVideoDetect.attachMotionData` sends when there is motion (live motion map).
- [ ] `FileManager.downloadFile` and `log.startFind` (they return `internal error`).
- [ ] Confirm the automatic switch to daylight saving time (last Sunday of March).

## To test
- [ ] FTP upload: **the firmware rejects `setConfig NAS`** (even with its own values, `result:false` with no error).
      Try `RecordStoragePoint` + another route (`netApp`/`storage` with another method?) or assume it can't be done.
- [ ] Email: with `Email` + `MailEnable` enabled and real detections (VideoMotion and SmartMotionHuman), the camera
      **never connected** to the local SMTP server; `netApp.sendTestMail` → false. It seems disabled in the Imou firmware.
- [ ] That AudioAnomaly/AudioMutation events and SD/network alerts (Dahua names) actually arrive.
- [ ] Semantics of `RecordMode.Mode` and `AutoMaintain.AutoRebootDay` (per the Dahua API, unverified).
- [ ] **PTZ** on a motorized camera: `imou ptz info` (via Dahua or ONVIF?), `move`, `presets`, `goto`, `save`.
      Verify Dahua codes and whether `ptz.factory.instance` needs `{"channel":0}`.
- [ ] Play the `.ts` files from `record`/`download` in VLC (structurally validated).
- [ ] `watch` saving the snapshot on a real detection.
- [ ] `snapshot --full` (needs PyAV/ffmpeg to decode H.265).
- [x] go2rtc 1.10 with the generated `go2rtc.yaml`: all three cameras show video.
- [ ] Light and siren on detection on the camera with a spotlight (Light and siren form, "Luz y sirena").

## Ideas

- [ ] `imou passwd` to change the password.
- [x] `imou schedule` prepares systemd/cron. Pending: the user enabling it and choosing how to be notified.
- [ ] Live motion map in the web UI.
- [ ] Home Assistant integration.
