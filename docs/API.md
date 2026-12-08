# Mapa del API (IPC-F42-D, firmware 2.800.0000000.18.R)

Obtenido con `<servicio>.listMethod` y probando lecturas. ✅ = probado y funciona,
❌ = devuelve error, — = no probado. ⚠ = peligroso (puede inutilizar la cámara o borrar datos;
`imou call` lo bloquea).

## Servicios y métodos

| Servicio | Métodos |
|---|---|
| magicBox | getDeviceType ✅, getDeviceClass ✅, getSoftwareVersion ✅, getHardwareVersion ✅, getSerialNo ✅, getProductDefinition ✅, getSystemInfoNew ✅, getOSInfo ✅, getVendor ✅, getMarketArea ✅, getTracingCode ✅, getBootParameter ✅, getOtpInfo ✅, getAntiFallBackCaps ✅, getWorkModeCaps ✅, reboot —, shutdown ⚠, resetSystem ⚠, setBootParams ⚠, setOtpInfo ⚠, setAntiFallBackInfo ⚠, setTracingCode ⚠ |
| global | getCurrentTime ✅, setCurrentTime —, keepAlive ✅, logout ✅ |
| configManager | getConfig ✅, setConfig ✅, getDefault —, getMemberNames ✅, setTemporaryConfig —, restoreTemporaryConfig —, exportPackConfig —, restore ⚠, restoreExcept ⚠, deleteConfig ⚠, importPackConfig ⚠ |
| userManager | getCaps ✅, getAuthorityList ✅, getUserInfoAll ✅, getGroupInfoAll ✅, getActiveUserInfoAll ✅, getUserNum, getUserInfo, getGroupInfo, getUserInfoByPage, addUser, modifyUser, modifyPassword, addGroup, modifyGroup, deleteUser ⚠, deleteGroup ⚠ |
| netApp | getNetInterfaces ✅, scanWLanDevices ✅ (`{"Name":"wlan0","SSID":""}`), getDevApInfo ✅ (RSSI), sendTestMail — |
| storage | getDeviceAllInfo ✅, getDeviceNames ✅, getCaps ✅, getDirectoryPaths ❌ |
| devStorage (instancia) | getDeviceInfo —, eject —, formatPatition ⚠ |
| devVideoInput | getCaps ✅, getCapsEx ✅, getVideoInStatus ✅, getFocusStatus, autoFocus, adjustFocus, forceInfraredLight — |
| devVideoDetect | getCaps ✅, attachMotionData/detachMotionData — |
| encode | getCaps ✅, getSmartCaps ✅, getConfigCaps ❌ |
| devAudioInput / devAudioOutput | getCaps ✅ / closePlayAlg — |
| snapManager | getCaps ✅, snapshot ✅ (no devuelve ruta), attachFileProc — |
| mediaFileFind (instancia `factory.create`) | findFile ✅, findNextFile ✅, close ✅, destroy ✅ |
| eventManager (instancia) | attach ✅, detach ✅, getCaps ✅, getEventIndexes ✅, notify, getEventData… |
| log (instancia) | getCaps ✅, startFind ❌, getCount, doFind, doSeekFind, stopFind, clear ⚠ |
| recordManager | getCaps ✅, start/stop — |
| alarm | getInState ✅, getAlarmCaps ✅ |
| upgrader | getState ✅, getUpdateSerial ✅, prepare/appendData/execute ⚠ (firmware) |
| CloudUpgrader | getAutoCheck ✅, getState ✅, check —, execute ⚠ |
| Security | getEncryptInfo ✅, modifyPasswordPlain, addUserPlain |
| PasswdFind | getContact ✅, getDescript ❌, checkAuthCode, resetPassword, setContact |
| DevInit | getStatus ✅, account ✅ (por DHIP), access, getCurrentTime, setCurrentTime |
| FileManager (instancia) | downloadFile ❌, downloadPiece ❌, uploadFile, preUploadFile |
| system | listMethod ✅, getCaps ✅, multiSec, attachSec, detachSec |

## Secciones de configuración (52)

Red: `Network` `WLan` `AccessPoint` `DVRIP` `RTSP` `Web` `Multicast` `AccessFilter` `DeviceDiscovery` `Telnet` `Email` `NAS`
Hora: `NTP` (`TimeZone` = índice: 0 → GMT+0, 1 → GMT+1, … 13 → GMT+8) `Locales` (DST)
Vídeo: `Encode` `EncodeEncrypt` `SmartEncode` `VideoInOptions` `VideoInMode` `VideoColor` `VideoInDayNight`
`VideoInSharpness` `VideoInDenoise` `VideoImageControl` (Mirror/Flip/Rotate90) `VideoWidget` (OSD) `ChannelTitle` `VideoStandard`
Luz: `Lighting` `LightingScheme` (InfraredMode…)
Detección: `MotionDetect` `SmartMotionDetect` (Human/Vehicle) `AudioDetect`
Grabación: `RecordMode` `Record` `RecordStoragePoint` `Snap` `MediaGlobal` (OverWrite) `StorageGroup`
Avisos: `LoginFailureAlarm` `NetAbort` `IPConflict` `StorageNotExist` `StorageFailure` `StorageLowSpace`
Audio: `AudioInput` `AudioInputVolume` `AudioOutputVolume`
Nube / plataformas: `VSP_PaaS` (nube Imou/Lechange) `T2UServer` (P2P) `VSP_GAYS` (GB28181) `VSP_CGI`
Sistema: `General` (bloqueo de login) `AutoMaintain` (reinicio programado)

`TimeSection`: lista por día de la semana de 6 franjas `"MÁSCARA HH:MM:SS-HH:MM:SS"`; la máscara son
bits de tipo de grabación/evento (en esta cámara `393222` = 0x60006 en `Record` y `Snap`).

## Hechos del dispositivo

- SoC Fullhan **FH8852**, Linux, plataforma "HummingBird", RTC presente.
- Anti-rollback por **OTP** (`getAntiFallBackCaps → {"Type":"OTP"}`, `publicKeySHA` escrito):
  el firmware muy probablemente va firmado → no se puede instalar firmware arbitrario por `upgrader`.
- Nube Imou (`VSP_PaaS`) y P2P (`T2UServer`) desactivados mientras no se vincula a la app.
- `ConfigBackupFilelist.VersionType: Encrypt` → el `exportPackConfig` sale cifrado.
- Botón WiFi: doble pulsación → `SoftAPV2` (modo punto de acceso para emparejar).

## Textos sobre el vídeo (OSD) y logo Imou

- El logo "imou" de la esquina inferior derecha es el **OSD común**: `VideoWidget[0].CommonOsdEnable`
  (`magicBox.getProductDefinition` → `ForceCommonOsd: 1`, `CommonOSDCount: 1`). Con `false` desaparece.
- En esa misma esquina está el **título del canal**: texto en `ChannelTitle[0].Name` y visibilidad en
  `VideoWidget[0].ChannelTitle.EncodeBlend` (grabación/RTSP) y `.PreviewBlend`.
- Fecha y hora: `VideoWidget[0].TimeTitle.EncodeBlend`.
- La foto ONVIF de la IPC-F42 (SSC327DE, 16.R) sale **sin** textos (ni fecha ni logo); en las IPC-F42-D sí
  los lleva.
- `imou osd --name "Ubicación"` hace todo esto con copia previa.

## Hora: zona, horario de verano y NTP

- `global.setCurrentTime` espera la hora **local** de la cámara.
- `Locales.DSTStart/DSTEnd`: `Month`, `Week` (-1 = última, 1..5 = n-ésima; 0 = fecha fija con `Day` = día del
  mes), `Day` (día de la semana, 0 = domingo), `Hour`, `Minute`. La app Imou pone `Week -1, Day 0`, meses 3 y 10,
  pero a las 0:00; las horas oficiales UE son 2:00 (inicio) y 3:00 (fin). `dvrip.dst_active()` evalúa las reglas.
- **Sin reloj con pila**: tras reiniciar, la hora es `2000-01-01 01:00`. Con NTP local (`NTP.Address` = router)
  se corrige en menos de un minuto (comprobado).

## Zonas de detección de movimiento

- `devVideoDetect.getCaps`: cuadrícula `MotionColumns` 22 × `MotionRows` 18, `MotionDetectWindow` 4 zonas,
  `SmartMotion.SmartType: ["Human"]`.
- `MotionDetect[0].MotionDetectWindow[i]`: `Region` = 18 enteros (uno por fila), máscara de 22 bits
  (4194303 = fila entera); `Sensitive` 0-100; `Threshold` (% del área); `Window` en coordenadas 0-8191.
  Orden de bits: bit 0 = columna izquierda según la convención Dahua — **pendiente de verificar** con movimiento real.
- `devVideoDetect.factory.instance {"channel":0}` + `attachMotionData {}` se aceptan, pero sin movimiento no
  llega ninguna notificación (probado 15 s).
- La web tiene un editor en `/zones`.

## Eventos (`eventManager`)

`eventManager.factory.instance` → `eventManager.attach {"codes":["All"]}`; llegan notificaciones
`{"SID", "eventList":[{"Code","Action","Index","Data":{"LocaleTime","UTC","Name"}}]}`. Vistos con una persona
cruzando (IPC-F42, 2026-12-08):

| Código | Qué es |
|---|---|
| `VideoMotion` Start/Stop | movimiento en las zonas de `MotionDetect` |
| `SmartMotionHuman` Start/Stop | detección inteligente de persona (~10 s después del movimiento) |

`imou watch DIR` se suscribe a todas las cámaras y guarda foto + registro en cada `Start`.

## PTZ (cámaras motorizadas)

**Probado** en IPC-A43 (fw 19.R) e IPC-A22E (fw 13.R, Lechange):

| | IPC-A43 | IPC-A22E |
|---|---|---|
| `ptz.listMethod` | start, stop, getCurrentProtocolCaps, factory.instance, moveAbsolutely, moveContinuously, stopMove, getStatus | igual sin getStatus |
| Posición | `getStatus` → `Position "giro,incl,zoom"` (décimas de grado), `MoveStatus` | no disponible |
| Presets | (sección `PtzPreset` da error) | sección `PtzPreset`: 8 × `{Name, Enable, Position}`; caps `PresetMax 25` |
| Mover | `ptz.start/stop {code: Left…, arg2: velocidad}` ✔ | ✔ |
| Absoluto | `ptz.moveAbsolutely {"position":[x,y,0],"speed":[1,1,1]}` con `x = 1 − décimas/1800` ✔ | — |

`getCurrentProtocolCaps` (A22E): `Pan/Tile/Preset/MoveAbsolutely true`, `Zoom/Focus/Iris false`,
`PanSpeedMax 255`, `PresetMax 25`, `TourMax 8`.

Notas previas (antes de tener una PTZ):

- **ONVIF** `/onvif/ptz_service`: las cámaras fijas también exponen un nodo `PTZ000` (velocidades -1..1,
  `MaximumNumberOfPresets 0`, sin zoom ni "home"), perfil `Profile000`. `GetStatus` responde; `Stop` da
  "profile token does not reference a PTZ configuration"; `GetPresets` "not implemented". Sirvió para validar el
  formato. Según usuarios de Home Assistant, las Imou PTZ se mueven con `ContinuousMove`, pero sus presets ONVIF
  no funcionan.
- **Dahua** (DVRIP): `ptz.factory.instance`, `ptz.start`/`ptz.stop` `{"code","arg1","arg2","arg3","arg4"}`,
  `ptz.getPresets` → `{"presets":[{"Index","Name"}]}`, `ptz.getStatus` → `{"status":{"Postion",...}}`
  (fuente: librería ipcmanview). Códigos según la API HTTP de Dahua: `Up Down Left Right LeftUp RightUp LeftDown
  RightDown ZoomTele ZoomWide GotoPreset SetPreset` (velocidad 1-8 en `arg2`; nº de preset en `arg2`).
  Las cámaras fijas no tienen el servicio `ptz`.
- `imoulocal/ptz.py` elige Dahua si la cámara anuncia `ptz.listMethod`; si no, ONVIF.

## Imagen, vídeo y máscaras

- Imagen: hay 3 perfiles (día, noche, normal) en `VideoColor[0][i]`, `VideoInSharpness[0][i]`,
  `VideoInDayNight[0][i]`, `VideoInBacklight[0][i]`; `VideoInMode` (`Mode 0`, `Config [0]`) indica que se usa el 0.
  Día/noche `Mode`: `Brightness` (automático), `Color`, `BlackWhite`. Contraluz: `Off`, `Backlight`,
  `GlareInhibition`, `WideDynamic`.
- Vídeo: `Encode[0].MainFormat[0..3]` (normal, movimiento, alarma…; la app los deja iguales) y
  `ExtraFormat[0..2]`. `encode.getConfigCaps` da `internal error`; las resoluciones válidas están en
  `magicBox.getProductDefinition` → `EncodingResolutionLimit` (principal `2560x1440, 1080P, 1_3M, 720P`;
  secundario `VGA, 640x360, QVGA`) y `MaxMainStreamBitrate` (4096). `StreamSourceEncode` muestra cómo lo presenta
  la app: "4MP" o "1080P". La app puede dejar una cámara de 4 MP grabando a 1080P.
- Máscaras de privacidad: `VideoWidget[0].Covers[0..3]`, `Rect` en 0-8191 y `EncodeBlend`/`PreviewBlend`.
- La web (`/image`, `/masks`) valida contra estos valores, hace copia y relee tras guardar.

## Grabación, sonido, mantenimiento, FTP y seguridad

| Sección | Campos | Notas |
|---|---|---|
| `RecordMode[0]` | `Mode` 0 = según horario, 1 = siempre (manual), 2 = desactivada | semántica según la API Dahua |
| `Record[0]` | `TimeSection` 8 días × 6 franjas `"MÁSCARA HH:MM:SS-HH:MM:SS"`, `PreRecord` | máscara: bit 0 continua, bit 1 detección, bit 2 alarma; +16 flujo secundario. De fábrica/app: `393222` = 0x60006 (solo detección) |
| `MotionDetect[0].EventHandler` | `RecordEnable`, `RecordLatch` (s tras el movimiento), `SnapshotEnable` | |
| `SmartEncode[0]` | `Enable` (H.265+) | conflictos en `ProductDefinition.SmartEncodeConflict` |
| `AudioDetect[0]` | `Enable`, `AnomalyDetect` + `AnomalySensitive`, `MutationDetect` + `MutationThreold` (sic) | eventos `AudioAnomaly`/`AudioMutation` (nombres Dahua, sin verificar) |
| `AudioInputVolume`, `AudioOutputVolume` | `[0-100]` | |
| `AutoMaintain` | `AutoRebootEnable`, `AutoRebootDay` (-1 nunca, 0-6 dom-sáb, 7 diario), `Hour`, `Minute` | días según la API Dahua |
| `StorageLowSpace` (`LowerLimit` %), `StorageFailure`, `StorageNotExist`, `NetAbort`, `IPConflict`, `LoginFailureAlarm` | `Enable` | generan eventos |
| `NAS[0]` (FTP) | `Enable`, `Address`, `Port`, `UserName`, `Password`, `Directory` | `NAS[1]` iSCSI, `NAS[2]` NFS |
| `RecordStoragePoint[0]` | `{TimingRecord, VideoDetectRecord, AlarmRecord, …SnapShot}.{Local, FTP, …}` | qué se sube |
| `AccessFilter` | `Enable`, `Type: TrustList`, `TrustList`, `TrustEnable` | la web no deja activarla sin la IP propia |
| `Multicast.RTP[*].Enable`, `Telnet.Enable` | | multicast activado de fábrica (224.1.2.4) |
| `Email` | servidor SMTP, destinatarios | `netApp.sendTestMail`; requiere un SMTP accesible (no implementado en la web) |

- **`setConfig NAS` devuelve `result: false` sin error** en el IPC-F42-D (fw 18.R), aunque se reenvíe la tabla
  tal cual: la subida FTP no es configurable por esta vía. El resto de secciones de la tabla sí aceptan escritura.
- No hay método para probar el FTP (`SupportFtpTest` está en la definición de producto pero no se encontró el método).
- Con varias sesiones abiertas a la vez (p. ej. `imou watch` + la web), `getConfig` falla a veces con
  `Authority:check failure` (285278249): es pasajero, `dvrip.Client` reintenta.

## Otras capacidades revisadas

| Qué | Resultado |
|---|---|
| Fotos programadas en la SD (`Snap`) | `snapManager.getCaps` → `SupportSnapSchedule: false`: **no soportado** (usar `imou timelapse`) |
| Seguimiento automático (`IntelliTracker` en la definición de producto) | sin sección de configuración en cámaras fijas; es de las PTZ |
| Login cifrado (`DVRIP_TLS`) | la sección `DVRIP` no tiene puerto TLS (`TCPPort 37777`, `UDPPort 37778`, `MaxConnections 10`); no implementado |
| `VSP_GAYS` | protocolo GB28181 (vídeo vigilancia estatal china), desactivado |
| Imagen avanzada | `VideoInExposure` (`Compensation`, `AntiFlicker`, `GainMax`…), `VideoInWhiteBalance` (`Mode`, ganancias), `VideoInDenoise` (`2DLevel`, `3DAutoType.AutoLevel`) — perfil 0 |
| Luz y sirena al detectar | `MotionDetect/SmartMotionDetect[0].EventHandler.LightingLink{Enable, FilckerLightType, FilckerTimes, FilckerIntevalTime}` y `VoiceEnable` (sin probar en una cámara con foco) |
| Vídeo cifrado | `EncodeEncrypt[0][0].EncryptEnable` (AES); los reproductores normales dejan de ver el vídeo |
