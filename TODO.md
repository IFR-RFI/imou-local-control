# Pendiente

## Por investigar
- [ ] Nombres válidos de `LightingScheme.LightingMode` (solo se conoce `InfraredMode`) para controlar la luz blanca.
- [ ] Disparar la sirena manualmente (solo se ve `SirenFileManager` en la definición de producto).
- [ ] Verificar el orden de bits de las zonas de movimiento (`/zones` en la web).
- [ ] Qué envía `devVideoDetect.attachMotionData` cuando hay movimiento (mapa de movimiento en vivo).
- [ ] `FileManager.downloadFile` y `log.startFind` (devuelven `internal error`).
- [ ] Confirmar el cambio automático al horario de verano (último domingo de marzo).

## Por probar
- [ ] Subida FTP: **el firmware rechaza `setConfig NAS`** (incluso con sus propios valores, `result:false` sin error).
      Probar `RecordStoragePoint` + otra vía (¿`netApp`/`storage` con otro método?) o asumir que no se puede.
- [ ] Correo: con `Email` + `MailEnable` activos y detecciones reales (VideoMotion y SmartMotionHuman), la cámara
      **no conectó nunca** al SMTP local; `netApp.sendTestMail` → false. Parece desactivado en el firmware Imou.
- [ ] Que lleguen de verdad los eventos AudioAnomaly/AudioMutation y los avisos de SD/red (nombres Dahua).
- [ ] Semántica de `RecordMode.Mode` y `AutoMaintain.AutoRebootDay` (según la API Dahua, sin verificar).
- [ ] **PTZ** en una cámara motorizada: `imou ptz info` (¿vía Dahua u ONVIF?), `move`, `presets`, `goto`, `save`.
      Verificar códigos Dahua y si `ptz.factory.instance` necesita `{"channel":0}`.
- [ ] Reproducir en VLC los `.ts` de `record`/`download` (validados estructuralmente).
- [ ] `watch` guardando la foto en una detección real.
- [ ] `snapshot --full` (necesita PyAV/ffmpeg para decodificar H.265).
- [x] go2rtc 1.10 con el `go2rtc.yaml` generado: las tres cámaras dan imagen.
- [ ] Luz y sirena al detectar en la cámara con foco (formulario "Luz y sirena").

## Ideas

- [ ] `imou passwd` para cambiar la contraseña.
- [x] `imou schedule` prepara systemd/cron. Pendiente: que el usuario lo active y elija cómo avisar.
- [ ] Mapa de movimiento en vivo en la web.
- [ ] Integración con Home Assistant.
