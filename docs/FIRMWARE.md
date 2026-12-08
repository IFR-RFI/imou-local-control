# ¿Se puede cambiar el firmware por uno con interfaz web?

Resumen: **no es recomendable, y probablemente no sea posible por software.** La alternativa práctica
es la interfaz web local de este repositorio (`imou web`) más ONVIF/RTSP para cualquier NVR.

Investigación de diciembre de 2026. Fuentes al final.

## Lo que dice la propia cámara (verificado)

| Dato | Valor | Implicación |
|---|---|---|
| SoC | Fullhan **FH8852** (`magicBox.getSystemInfoNew`) | sin indicar variante (V100/V200/V210) |
| Firmware | 2.800.0000000.18.R (2024-05-24) | más nuevo que cualquier firmware público encontrado |
| Anti-rollback | `getAntiFallBackCaps → {"Type":"OTP"}` | no se puede volver a versiones anteriores |
| OTP | `publicKeySHA: isWrited=true`, `HteeEnable: isWrited=true` | clave pública grabada en el chip → firmware **firmado** |
| CGI/web | `SupportCGICfg: false`, HTTP solo responde ONVIF | la línea "IPC-Consumer" no tiene web por diseño |
| Actualización | `upgrader.prepare/appendData/execute` por DVRIP, `CloudUpgrader` | solo aceptará imágenes firmadas por Imou/Dahua |

## Opciones

### 1. Otro firmware oficial (Dahua, Amcrest) — ❌ no recomendable
- Imou no publica firmware descargable para la F42/F42-D; se actualiza desde la app.
- El único archivo público asociado a esta plataforma es un firmware **Amcrest de 2022**: más antiguo
  (el anti-rollback lo rechazará) y tampoco tiene web.
- Precedente: en una IPC-F42P alguien intentó cargar firmware Dahua con ConfigTool; se paró al 50 % y la
  cámara volvió al firmware Imou (no se brickeó, pero no funcionó).
- Hay casos de cámaras Imou/Dahua brickeadas en actualizaciones fallidas, recuperables solo por puerto serie.

### 2. OpenIPC (firmware libre) — ⚠ solo para expertos, alto riesgo
- OpenIPC tiene el FH8852 en estado **WIP/MVP** (V200: vídeo básico, desarrollo parado).
- Instalación: abrir la cámara, adaptador serie (UART 3,3 V), interrumpir el arranque y cargar por
  TFTP/SD, tras copiar la flash original.
- Con firmware firmado y clave en OTP, es probable que el cargador de arranque esté bloqueado → inviable
  o muy difícil. Aunque funcionara, se perderían funciones (IR, audio, WiFi poco pulidos).

### 3. Lo que sí funciona: control local sin cambiar firmware — ✅
- **Este repositorio**: `imou web` (interfaz web local), `imou config/wifi/time/recordings/...` (DVRIP 37777).
- **ONVIF** (puerto 80, usuario admin): perfiles, flujo principal 2560×1440 y secundario 640×480, eventos,
  imagen. Sirve para Home Assistant (integración ONVIF), Frigate, go2rtc (web en :1984), Agent DVR.
- **RTSP** (554): directo, reproducción e incluso archivos de la microSD.
- Bloquear la salida a internet de la cámara en el router (ya lo tienes) → 100 % local.
- Integraciones a evitar si quieres local: "Imou" de Home Assistant e `imou_life` usan la **nube**.
  La integración "Dahua" (rroller) usa CGI, que este firmware no tiene.

## Recomendación

No flashear. Usar `imou web` + ONVIF/RTSP. Si algún día se quiere experimentar con OpenIPC, hacerlo
con una cámara de repuesto, tras identificar la variante exacta del chip abriendo la carcasa, y
asumiendo que puede quedar inservible.

## Fuentes
- https://www.imou.com/support/download/firmware
- https://dahua.randomcpu.com/device/ipc-f42-d-imou/
- https://github.com/user2684/imou_life/issues/53
- https://www.ipcamtalk.com/threads/alternative-firmware-for-ipc-f42p-imou-bullet-2c.65703
- https://ipcamtalk.com/threads/imou-cruiser-2-5mp-firmware-upgrade-failed.73191/latest
- https://forum.domoticz.com/viewtopic.php?t=39560
- https://openipc.org/cameras/vendors/fullhan
- https://openipc.org/cameras/vendors/fullhan/socs/fh8852v200
- https://github.com/OpenIPC/wiki/blob/master/en/installation.md
- https://community.home-assistant.io/t/unable-to-configure-imou-camera-bullet-2c-with-onvif/230383
- https://github.com/rroller/dahua
- https://www.home-assistant.io/integrations/imou/
- https://github.com/AlexxIT/go2rtc
