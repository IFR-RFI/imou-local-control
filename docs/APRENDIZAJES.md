# Lo aprendido con las cámaras Imou (sin nube, sin apps)

Resumen de todo lo descubierto al controlar cámaras Imou **solo en local**, sin la app Imou Life, sin
ConfigTool y con su salida a internet bloqueada en el firewall. Los detalles de protocolo están en
[`PROTOCOL.md`](PROTOCOL.md) y [`API.md`](API.md); el firmware en [`FIRMWARE.md`](FIRMWARE.md).

Probado con IPC-F42-D (Fullhan FH8852, firmwares 2.800.0000000.17.R y .18.R), IPC-F42 e IPC-F42FE (SigmaStar
SSC327DE, 2.800.0000000.16.R) y las motorizadas IPC-A43 (2.800.0000000.19.R) e IPC-A22E (2.680.0000000.13.R,
marca "Lechange"). Todo lo que se cuenta aquí se comprobó contra cámaras reales salvo donde se indica.

---

## 1. Qué es una cámara Imou por dentro

- Imou es una marca de **Dahua** (`Vendor: LC`). Hablan los mismos protocolos que una Dahua profesional, pero
  con el firmware recortado: **no hay web de administración ni CGI**.
- Puertos que importan:

  | Puerto | Para qué |
  |---|---|
  | UDP 37810 (multicast 239.255.255.251) | **DHIP**: descubrimiento y poner la contraseña inicial |
  | TCP 37777 | **DVRIP**: login + JSON-RPC → *toda* la configuración |
  | TCP 554 | **RTSP**: vídeo en directo, reproducción y archivos de la microSD |
  | TCP 80 | solo **ONVIF** y una **foto JPEG**; cualquier otra ruta se queda colgada |

- Modelos distintos (otro chip, otro firmware) se comportan igual: un mismo programa sirve para todas.

## 2. Descubrir e inicializar (DHIP)

- Paquete: cabecera de 32 bytes + JSON **terminado en byte nulo**. Sin ese `\0`, ConfigTool ignora la respuesta.
- `"uni": 1` hace que la cámara responda por unicast. Las peticiones a una cámara concreta llevan su `"mac"`.
- **La cámara no da errores**: si la petición está mal formada, simplemente no contesta. Y si se le envían
  ráfagas, deja de contestar un rato → espaciar peticiones (~1 s).
- `Init & 3`: 1 = sin contraseña, 2 = inicializada.
- Poner la contraseña: `Security.getEncryptInfo` (clave RSA-2048) → `DevInit.account` con el texto
  `{ "Mail" : "", "name" : "admin", "pwd" : "…" }\n` cifrado en **AES-128-ECB** (relleno de ceros) y la clave
  AES cifrada con RSA PKCS#1 v1.5 en hexadecimal. Formato exacto en `PROTOCOL.md`.
- **Cómo se averiguó:** adivinar el formato no funcionó (la cámara callaba). Se resolvió haciendo que el PC se
  anunciara como una **cámara falsa sin inicializar** (`tools/fake_cam.py`) con una clave RSA propia: ConfigTool
  le envió su petición cifrada con esa clave y se pudo descifrar y leer.
- **ConfigTool falla con máscaras que no son /24** ("la cámara está en otro segmento") y no envía nada.
  Con /22 hay que poner temporalmente /24 en el PC. La herramienta propia no tiene ese problema.
- `192.168.1.108` es la **IP de fábrica** de Dahua y la mantienen varias cámaras a la vez como IP secundaria:
  identificar siempre por **número de serie**, nunca por esa IP.
- Con cable y WiFi activos la cámara tiene dos IPs y responde a veces por una, a veces por otra.
- **No todas contestan siempre al descubrimiento**: la IPC-A43 casi nunca aparece aunque DVRIP funcione. Guardar
  las cámaras ya vistas (serie → IP) y probar su puerto 37777 directamente.

## 3. Login y llamadas (DVRIP, TCP 37777)

- Login en dos pasos (realm + random → hash con MD5 y el "gen1" de Dahua). Bytes 8–9 de la respuesta = código.
- **Bloqueo: 5 intentos fallidos → 300 s.** Probar contraseñas de una en una.
- Después, JSON-RPC: `{"method","params","id","session"[,"object"]}`. Los servicios con estado se crean con
  `factory.instance`/`factory.create` y se usa el número devuelto en `"object"`.
- `<servicio>.listMethod` lista los métodos de cada servicio (no existe un listado global).
- La cámara acepta pocas sesiones: **una conexión cada vez** y no encadenar peticiones sin pausa.
- Con varias sesiones a la vez, `getConfig` falla a veces con `Authority:check failure` (285278249) aunque la
  contraseña sea buena: es pasajero y basta con reintentar tras 1–2 s.

## 4. Configuración: leer, cambiar y no romper

- `configManager.getConfig/setConfig {"name": …}`; `getDefault` da los valores de fábrica.
- **Siempre copia antes de cambiar** y **relee después**: la cámara a veces **ajusta valores por su cuenta**
  al guardar (p. ej. subió brillos de 0 a 100 en `Lighting_V2` y no dejó volver a 0).
- Algunas secciones son listas (`MotionDetect[0]`), otras objetos (`Locales`): la ruta cambia.
- Secciones útiles:

  | Sección | Para qué |
  |---|---|
  | `NTP` | zona horaria (`TimeZone`, índice Dahua: 1 = GMT+1) y servidor de hora |
  | `Locales` | horario de verano |
  | `VideoWidget`, `ChannelTitle` | textos sobre el vídeo, logo |
  | `MotionDetect`, `SmartMotionDetect` | detección, zonas, qué hacer al detectar |
  | `Lighting_V2`, `LightingScheme` | infrarrojos / luz blanca |
  | `WLan` | WiFi |
  | `VSP_PaaS`, `T2UServer` | nube Imou y P2P |
  | `MediaGlobal`, `Encode` | sobrescritura de la SD, calidad de vídeo |

## 5. La hora (más importante de lo que parece)

- **No tienen reloj con pila**: tras un reinicio o corte de luz arrancan el **1-1-2000**.
- De fábrica usan `time.windows.com`; con internet bloqueado **nunca sincronizan**. Solución: NTP contra un
  servidor local (el router suele servir). Con eso la hora se corrige en menos de un minuto tras arrancar.
- `global.setCurrentTime` espera la hora **local** de la cámara, no UTC.
- De fábrica vienen en **GMT+8** (`TimeZone 13`).
- Horario de verano (`Locales`): `Week -1` = última semana, `Day 0` = domingo. UE: marzo 2:00 → octubre 3:00.
  La app Imou lo configura a las 0:00.
- Las grabaciones y eventos usan la hora local de la cámara. **Si el PC está en otra zona (p. ej. UTC), hay
  que calcular los intervalos de búsqueda en la hora de la cámara** o se pierden las últimas grabaciones.

## 6. Vídeo

- RTSP: directo `/cam/realmonitor?channel=1&subtype=0|1`; reproducción `/cam/playback?…&subtype=0&starttime=…`
  (**sin `subtype=0` da 404**); archivos de la SD directamente por su ruta (`/mnt/sd/…dav`).
- Principal **H.265**, secundario **H.264**, audio **AAC-LC 16 kHz**. Fotograma clave cada 2 s.
- Las marcas de tiempo RTP empiezan en 0 en audio y vídeo → se sincronizan sin RTCP.
- **Sin ffmpeg**: se puede depaquetizar RTP y escribir MPEG-TS en Python puro (`imoulocal/rtsprec.py`).
- Las grabaciones de la SD **solo llegan a velocidad real** (`Scale` se ignora; con `Speed` deja de enviar).
  Al terminar un archivo **no cierra la conexión**: el fin se detecta por silencio.
- La descarga por `FileManager` existe pero da `internal error`: RTSP es la vía que funciona.
- Foto: `http://IP/onvifsnapshot/media_service/snapshot?channel=1&subtype=0`, digest. **Siempre 640×480**
  (o 640×360), la resolución no se puede cambiar. En la IPC-F42 la foto sale **sin textos** (ni fecha).
- El digest de `urllib` de Python provoca **400 Bad Request** en firmwares antiguos: hay que hacerlo a mano.
- La IPC-A22E (firmware 2.680) **no tiene la foto por HTTP** (404): se saca un fotograma del RTSP.
- En RTP, **un paquete AAC puede llevar varias tramas** con una sola marca de tiempo: cada trama siguiente
  va +1024 muestras. Si no, los reproductores avisan de marcas repetidas.

## 7. Textos sobre la imagen y logo

- El logo "imou" es el **OSD común**: `VideoWidget[0].CommonOsdEnable = false` lo quita.
- En la misma esquina va el **título del canal**: `ChannelTitle[0].Name` + `VideoWidget[0].ChannelTitle.EncodeBlend`.
  Útil para poner la ubicación de cada cámara.
- El firmware 2.680 (IPC-A22E) acepta `CommonOsdEnable = false` pero **sigue mostrando el logo**.

## 8. Detección y eventos

- `eventManager.attach {"codes":["All"]}` → notificaciones `VideoMotion` y `SmartMotionHuman` con
  `Action: Start/Stop`. La detección de persona llega ~10 s después del movimiento.
- Zonas: cuadrícula **22 × 18**, 4 zonas; cada fila es una máscara de 22 bits. Orden de bits según la
  convención Dahua (bit 0 = izquierda), **sin verificar** todavía con movimiento real.
- `devVideoDetect.attachMotionData` se acepta, pero sin movimiento no envía nada (pendiente de estudiar).

## 9. Luces y sirena

- El firmware de todas declara luz blanca, infrarrojos, luz mixta y sirena, **tenga o no el hardware**: la
  configuración no dice qué cámara tiene foco.
- Con `LightingScheme` en `InfraredMode`, poner la luz blanca en `Manual` no la enciende. Faltan por averiguar
  los demás modos válidos.
- Al detectar: `EventHandler.LightingLink` (luz/parpadeo) y `VoiceEnable` (sirena). La app los activa; tras un
  reset quedan apagados. En `SmartMotionDetect` (personas) `LightingLink` solo tiene `Enable`.
- La que sí tiene foco y sirena (IPC-F42FE) viene en `LightingScheme: AIMode` y expone `CoaxialControlIO.control`
  (encendido manual de luz/sirena, sin probar). Las que no tienen foco vienen en `InfraredMode`: el modo es la pista.

## 9 bis. Lo que no tienen

- **Fotos programadas** en la SD: `snapManager.getCaps` → `SupportSnapSchedule: false` (aunque exista la sección `Snap`).
- **Login cifrado**: la sección `DVRIP` no tiene puerto TLS.
- **FTP y correo**: aunque las secciones existen, el firmware **rechaza `setConfig NAS`** (FTP) y, con el
  correo activado y detecciones reales, **nunca conecta** al servidor SMTP. `netApp.sendTestMail` devuelve false.
  Para avisos sin nube, la vía que funciona es escuchar eventos (`imou watch`).

## 9 ter. Cámaras motorizadas (PTZ)

- Se manejan por DVRIP (`ptz.*`), no hace falta ONVIF. **Cada modelo tiene un subconjunto distinto**: mirar
  `ptz.listMethod` y `ptz.getCurrentProtocolCaps` (límites de velocidad, nº de presets, si hay zoom).
- `ptz.start`/`ptz.stop` con `code` (`Left`, `Up`…) y velocidad en `arg2`: mover durante un tiempo y parar.
  Es **aproximado**: ir y volver el mismo tiempo deja la cámara unos grados desviada.
- `ptz.getStatus` (IPC-A43) → `Position "1771,0,0"` = giro e inclinación en **décimas de grado**.
- `ptz.moveAbsolutely {"position":[x,y,z]}` usa coordenadas **normalizadas**, no grados: medido, giro
  `x = 1 − décimas/1800` (de −1 a 1). Con valores fuera de rango no da error: va a un extremo.
  `ptz.start` con `PositionABS` se acepta pero no hace nada.
- La IPC-A22E no tiene `getStatus` ni `getPresets`: sus posiciones guardadas están en la configuración `PtzPreset`
  (`Name`, `Enable`, `Position`). `LeLensMask` es el "modo privacidad" (lente escondida).
- Con WiFi justa, una orden puede caducar a mitad: comprobar siempre la posición final.

## 10. Nube y app

- **La app Imou reinicializa la cámara** vinculada y activa la nube: para uso local, no vincularla.
- `VSP_PaaS.Enable` (nube) y `T2UServer.Enable` (P2P) a `false`; además bloquear su salida en el firewall.

## 11. Firmware

- Firmware **firmado** con protección anti-retroceso grabada en OTP: no se puede instalar un firmware propio
  "con web" por los cauces normales. Resumen y fuentes en `FIRMWARE.md`.
- Métodos que **nunca** se deben llamar a la ligera: reset, `upgrader.*`, parámetros de arranque, OTP,
  formatear la SD, borrar usuarios/configuración. La CLI los bloquea.

## 12. Lecciones de método

1. **Observar el tráfico real** (o hacerse pasar por el dispositivo) vence a adivinar formatos.
2. La cámara **calla** ante errores: si no responde, el fallo suele ser de formato, no de red.
3. **Una petición cada vez**, con pausas. Las ráfagas la bloquean temporalmente.
4. **Copia → cambio → relectura → comparar.** Y avisar si la cámara modifica algo por su cuenta.
5. Identificar cámaras por **número de serie**.
6. Probar primero en la cámara menos crítica.
7. Comprobar la zona horaria de **ambos** lados (PC y cámara) en todo lo que tenga fechas.
8. Antes de buscar un error en la cámara, descartar la herramienta (el digest de `urllib` era el culpable del 400).
9. **Lo que la configuración ofrece no implica que funcione**: FTP y correo existen y no hacen nada. Probar de
   verdad, con una restauración garantizada al acabar (copia → cambio → prueba → restaurar → comparar).
10. Al mover una PTZ, **anotar la posición inicial** para poder devolverla exactamente.

## 13. Seguridad

- Usar una contraseña distinta por cámara y distinta de la del WiFi.
- No exponer los puertos 37777/554/80 a internet. La web de `imoulocal` escucha solo en `127.0.0.1` por defecto.
- No compartir capturas de tráfico ni registros de la cámara falsa: pueden contener contraseñas descifradas.
