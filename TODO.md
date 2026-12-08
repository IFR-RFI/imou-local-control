# To do

## To investigate
- [ ] Valid names for `LightingScheme.LightingMode` (only `InfraredMode` is known) to control the white light.
- [ ] Triggering the siren manually (only `SirenFileManager` shows up in the product definition).
- [ ] Verify the bit order of the motion zones (`/zones` in the web UI).
- [ ] What `devVideoDetect.attachMotionData` sends when there is motion (live motion map).
- [ ] `FileManager.downloadFile` and `log.startFind` (they return `internal error`).
- [ ] Confirm the automatic switch to daylight saving time (last Sunday of March).

## To test
- [x] FTP upload and email: not usable on the tested Imou firmwares (`setConfig NAS` rejected; email never sent,
      `netApp.sendTestMail` → false). See `docs/LEARNINGS.md`. Still untested on the PTZ models.
- [ ] That AudioAnomaly/AudioMutation events and SD/network alerts (Dahua names) actually arrive.
- [ ] Semantics of `RecordMode.Mode` and `AutoMaintain.AutoRebootDay` (per the Dahua API, unverified).
- [x] **PTZ** on IPC-A43 and IPC-A22E: `ptz info`, `move`, `presets`, `goto`, `pos` (A43 only). See `docs/LEARNINGS.md` §9c.
- [ ] PTZ tours (`PtzTour`) and `ptz save` on a real camera.
- [ ] Play the `.ts` files from `record`/`download` in VLC (structurally validated).
- [ ] `watch` saving the snapshot on a real detection.
- [x] `snapshot --full` with ffmpeg (used on the IPC-A22E, which has no HTTP snapshot).
- [x] go2rtc 1.10 with the generated `go2rtc.yaml`: all three cameras show video.
- [x] Light on person detection configured on the IPC-F42FE (`SmartMotionDetect` → `LightingLink`).
- [ ] Confirm at night that the spotlight actually turns on when a person is detected.

## Network / blocking guide
- [ ] Reproduce under control the reboot loop without a reachable NTP server (how long until it starts, which models).
- [ ] NTP redirect for IPv6 (the documented rule is IPv4 only).

## Ideas

- [ ] `imou passwd` to change the password.
- [x] `imou schedule` prepares systemd/cron. Pending: the user enabling it and choosing how to be notified.
- [ ] Live motion map in the web UI.
- [ ] Home Assistant integration.
