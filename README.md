# imou-local-control

**A knowledge repository on how Imou (and Dahua) cameras work under the hood**, so that they can be
**configured by hand, locally**, without ConfigTool, without SmartPSS, without the Imou Life/DMSS app, without
the cloud and without internet.

> **What matters in this project is the documentation, not the web UI.** The goal is to understand and write
> down which protocols these cameras speak, which messages they accept, what each section of their
> configuration does and what pitfalls they have, so that anyone can manage them with their own tools or by
> hand. The code (`imoulocal`) is a **reference implementation** that shows the documented behaviour works; the
> web interface is just a convenient extra built on top of it.

## Related project

**[imou-cloud-block](https://github.com/IFR-RFI/imou-cloud-block)** covers the network side: these cameras keep
contacting the vendor's cloud even with the cloud turned off (some of it to hard-coded IPs, bypassing DNS). That
guide explains what they try to reach and how to block it with DNS (AdGuard Home) and the firewall (OPNsense,
nftables). This repository configures the cameras; that one makes sure they stay off the internet.

## Where to start

1. **[`docs/LEARNINGS.md`](docs/LEARNINGS.md)** — everything learned, in one place and in plain language:
   how to discover and initialize a reset camera, WiFi, time (they have no battery-backed clock), removing the
   cloud, text overlays and logo, detection, light and siren, PTZ, what does **not** work even though it shows
   up in the configuration, and lessons on method.
2. **[`docs/PROTOCOL.md`](docs/PROTOCOL.md)** — the protocols byte by byte and how they were worked out:
   **DHIP** (discovery and initialization over UDP, including the encryption of the initial password),
   **DVRIP** (login and JSON-RPC on port 37777, through which *all* configuration goes) and **RTSP** (video,
   microSD recordings).
3. **[`docs/API.md`](docs/API.md)** — reference of services, methods and configuration sections
   (`NTP`, `Locales`, `MotionDetect`, `VideoWidget`, `Encode`, `PtzPreset`…), with their values and meaning.
4. **[`docs/BLOCKING.md`](docs/BLOCKING.md)** — keeping the cameras off the internet: what they try to reach even
   with the cloud off, and how to stop it with DNS (AdGuard Home) and the firewall (OPNsense, nftables). Also
   published as a standalone guide: [imou-cloud-block](https://github.com/IFR-RFI/imou-cloud-block).
5. **[`docs/FIRMWARE.md`](docs/FIRMWARE.md)** — can a firmware with a web interface be installed? (short answer:
   no, it is signed).

## Configuring by hand

With what is documented, a DVRIP client is enough to read and change any setting. The included CLI lets you
talk to the camera "raw", method by method, just like the official apps do:

```bash
imou discover                                             # DHIP: cameras on the network, initialized or not
imou init xx:xx:xx:xx:xx:xx                               # set the password on a reset camera
imou --host IP methods configManager                      # which methods a service offers
imou --host IP call configManager.getConfig '{"name":"NTP"}'    # read a section
imou --host IP config set NTP Address=192.168.1.1         # change a value (with a prior backup)
imou --host IP call magicBox.getProductDefinition          # what the firmware says it can do
```

Every change made this way is explained in `docs/`: which section to touch, which values it accepts and what
effect it has.

## Tested models

Six models (three fixed and three motorized):

| Model | Type | SoC | Firmware |
|---|---|---|---|
| Imou IPC-F42-D | fixed, WiFi + wired | Fullhan FH8852 | 2.800.0000000.18.R (2024-05-24) and .17.R (2024-01-10) |
| Imou IPC-F42 | fixed, outdoor | SigmaStar SSC327DE | 2.800.0000000.16.R (2023-11-17) |
| Imou IPC-F42FE | fixed, outdoor, with **spotlight and siren** | SigmaStar SSC327DE | 2.800.0000000.16.R (2023-11-17) |
| Imou IPC-A43 | **motorized (PTZ)** | — | 2.800.0000000.19.R (2023-12-22) |
| Imou IPC-A22E | **motorized (PTZ)**, "Lechange" firmware | — | 2.680.0000000.13.R (2023-01-10) |
| Imou IPC-S6D-3M0WEB | **motorized pan/tilt bulb (Bulb Cam 2C)**, spotlight | — | 2.802.0000000.1.R (2026-07-20) |

Newer 2.802 firmware (IPC-S6D-3M0WEB) differs from the 2.800 generation: RTSP works without
`proto=Onvif`, SD playback and files work over RTSP, the spotlight uses a `Lighting_V2` +
`CoaxialControlIO` recipe, and physical privacy mode is cloud-only. See
[docs/devices/IPC-S6D-3M0WEB.md](docs/devices/IPC-S6D-3M0WEB.md).

Differences between the 2.800-generation models that the tool already takes into account:

| | F42-D / F42 | F42FE | A43 | A22E |
|---|---|---|---|---|
| Configuration, video, recording, events | ✔ | ✔ | ✔ | ✔ |
| Snapshot over HTTP | ✔ | ✔ | ✔ | ✘ (taken from the video) |
| Remove the logo | ✔ | ✔ | ✔ | ✘ (ignores it) |
| Light on person detection | no spotlight | ✔ (configurable; actual effect not yet verified) | — | — |
| Pan / tilt | — | — | ✔ | ✔ |
| Exact position (`ptz pos`) | — | — | ✔ | ✘ (does not report its position) |
| Shows up in automatic discovery | ✔ | ✔ | sometimes (remembered by serial number) | ✔ |
| FTP upload / email | ✘ | ✘ | untested | untested |

Everything was learned by talking directly to the cameras, observing their traffic and testing with backup and
restore; nothing comes from official documentation.

## Extra: web interface

On top of the above there is a local web UI (`imou web`) that uses the same documented methods. **It is not the
goal of the project**, just a convenient way to check that the documentation is correct. Screenshots taken in
**demo mode**, with cameras simulated from real recorded and anonymized responses; try it without cameras with
`python3 tools/demo_web.py` → http://127.0.0.1:8090

| All cameras | PTZ |
|---|---|
| ![Status of all cameras](docs/img/all-cameras.png) | ![PTZ control](docs/img/ptz.png) |
| **Image and video** | **Recording** |
| ![Image and video](docs/img/image-video.png) | ![Recording](docs/img/recording.png) |
| **Detection zones** | **Light and siren on detection** |
| ![Detection zones](docs/img/motion-zones.png) | ![Light and siren](docs/img/light-siren.png) |

## The reference implementation: what `imoulocal` does


| Task | Command |
|---|---|
| Find cameras on the network | `imou discover` |
| Set the password on a freshly reset camera | `imou init MAC` |
| Local web interface: status of **all** cameras, live view, PTZ, recordings, editor and **Settings**: quick settings, image and video, recording (mode, schedule, H.265+), sound (detection, volume), maintenance and alerts, FTP upload, email, light and siren, advanced image, security (IP list, encryption), privacy masks, zones | `imou web` (all cameras, with a selector; looks for new cameras every 5 min) or `imou --host IP web` → http://127.0.0.1:8080 |
| Device summary | `imou --host IP info` |
| Connect to a WiFi network / scan networks | `imou --host IP wifi scan` · `wifi set SSID` · `wifi status` |
| Read / change any configuration (with automatic backup) | `imou --host IP config get NTP` · `config set NTP TimeZone=1` |
| Full configuration backup | `imou --host IP config backup` |
| Time | `imou --host IP time get` · `time sync` (applies the camera's daylight saving time) |
| Check all cameras (time, SD, cloud, NTP…) | `imou health` (remembers the cameras it has seen and warns if one is missing; exit code 1 on problems, suitable for cron) |
| Receive recordings over FTP on this PC (**does not work on the tested Imou models**: they refuse to save the FTP configuration) | `imou ftpserver copies/ --allow 192.168.1.0/24` + web → Settings → FTP upload |
| Receive alert emails (with snapshot) on this PC (**the tested Imou models never actually send them**) | `imou smtpserver mail/ --allow 192.168.1.0/24` + web → Settings → Email |
| Frigate (NVR with local person detection) | `imou frigate -o frigate.yml` (not tested with a real Frigate) |
| Run watch/health/download automatically | `imou schedule` (prepares systemd/cron; installs nothing) |
| Timelapse | `imou timelapse fotos/ --every 300` |
| Live video in the browser (go2rtc) | `imou go2rtc -o go2rtc.yaml` |
| Copy settings between cameras | `imou copy-config Locales NTP --from IP --to IP2 IP3` |
| List microSD recordings | `imou --host IP recordings` (last 24 h, camera time) · `--since "2026-12-07 00:00:00"` |
| RTSP URLs (live, playback, SD file) | `imou --host IP url live --check` |
| JPEG snapshot | `imou --host IP snapshot foto.jpg` (640×480) · `--full` (2560×1440, needs PyAV/ffmpeg) |
| Save video with audio (without ffmpeg) | `imou --host IP record clip.ts --seconds 30` · `--path RUTA_SD` · `--start … --end …` |
| Copy recordings from the SD card (nightly backup) | `imou download copies/` (all cameras; skips those already copied) |
| Live events (motion…) | `imou --host IP events` |
| PTZ: pan, tilt, zoom, saved positions | `imou --host IP ptz info` · `ptz move left --seconds 1` · `ptz pos 177.1,0` (degrees) · `ptz presets` · `ptz goto 1` · "PTZ" page in the web UI (tested on IPC-A43 and IPC-A22E) |
| Watch all cameras: snapshot + log on person detection | `imou watch alerts/` · `--codes SmartMotionHuman,VideoMotion` |
| Remove the Imou logo and show the location | `imou --host IP osd --name "Garden"` · `osd` (view) · `osd --logo on` · `osd --time off` |
| Imou cloud status / disable it | `imou --host IP cloud status` · `cloud off` |
| ONVIF | `imou --host IP onvif info` · `onvif profiles` |
| Users, reboot | `imou --host IP users` · `reboot --yes` |
| Explore the API | `imou --host IP methods magicBox netApp` · `call METODO '{json}'` |

The camera can be specified with `--host IP`, `--serial NUMERO_DE_SERIE` or `--mac MAC`.
The password is prompted for on the keyboard or taken from the `IMOU_PASS` variable.

## Installation

```bash
cd imoulocal
python3 -m imoulocal.cli discover        # without installing: only needs 'cryptography'
# or, installed:
pip install -e .            # 'imou' command
pip install -e '.[video]'   # + PyAV for 'snapshot --full'
```

On Debian/Ubuntu: `sudo apt install python3-cryptography` (and `ffmpeg` for `record`).

## First steps with a reset camera

```bash
imou discover                         # shows up as "SIN INICIALIZAR" (uninitialized)
imou init xx:xx:xx:xx:xx:xx           # asks for the new password
export IMOU_PASS='...'                # so you don't have to type it every time
imou --serial NUMERO_DE_SERIE wifi scan
imou --serial NUMERO_DE_SERIE wifi set MI_WIFI
imou --serial NUMERO_DE_SERIE time get        # check the time zone (factory default is GMT+8)
imou --serial NUMERO_DE_SERIE config set NTP TimeZone=1   # GMT+1 (mainland Spain)
imou --serial NUMERO_DE_SERIE web
```

Lessons learned:
- **Enable NTP against a local server** (e.g. the router): the camera has no battery-backed clock and after a
  power cut it boots up in the year 2000. With internet blocked, the factory `time.windows.com` is useless,
  and **with no reachable time server they end up rebooting in a loop** (see `docs/BLOCKING.md`).
  `imou config set NTP Enable=true Address=192.168.0.1`
- European daylight saving time: `imou config set Locales DSTEnable=true DSTStart.Month=3 DSTStart.Week=-1
  DSTStart.Day=0 DSTStart.Hour=2 DSTEnd.Month=10 DSTEnd.Week=-1 DSTEnd.Day=0 DSTEnd.Hour=3`
- **Do not link the camera to the Imou app** if you want to keep it local: the app re-initializes it and enables
  the cloud.
- After a reset, connect it **by cable** to initialize it and configure the WiFi.
- `192.168.1.108` is Dahua's factory IP and several cameras share it: identify them by serial number.
- Several requests in a row without a pause make the camera stop responding for a while.

## Security

- `imou call` refuses to run dangerous methods (formatting the SD card, factory reset, firmware, boot
  parameters…) unless `--i-know-what-im-doing` is given.
- `config set` and the web UI save a backup of the section before every change in `local/backups/`.
- Output hides WiFi keys and passwords unless `--show-secrets` is given.
- `imou web` listens only on `127.0.0.1`; with `--bind 0.0.0.0` it requires a username/password.

## Research tools (`tools/`)

- `sniff_dhip.py` — records discovery/initialization traffic (e.g. ConfigTool's)
- `demo_web.py` — the web UI with simulated cameras (`tools/demo/fixture.json`: real recorded and anonymized calls)
- `fake_cam.py` — pretends to be an uninitialized camera to see what ConfigTool sends
  (**use only test passwords**: you will see them decrypted)

## Tests

```bash
python3 -m pytest tests            # or, without pytest:
python3 tests/run_without_pytest.py
```

## Disclaimer and license

Independent project, **not affiliated with Imou, Dahua or Lechange**; trademarks belong to their owners. It is
based on observing the behaviour of the author's own cameras on a local network. Use it only with cameras you
own: changing the configuration can leave a camera inaccessible (the tool makes backups before every change and
blocks dangerous methods, but with no guarantees).

License **GPL-3.0-or-later** (see [`LICENSE`](LICENSE)).
