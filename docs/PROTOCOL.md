# Protocolos de las cámaras Imou (Dahua) — lo aprendido

Investigado en una **Imou IPC-F42-D** (`Vendor: LC`, SoC Fullhan FH8852, firmware `2.800.0000000.18.R`,
2024-05-24) y comprobado también en otra IPC-F42-D (17.R) y una IPC-F42 (SigmaStar SSC327DE, 16.R):
mismo login DVRIP, misma configuración, mismo RTSP y misma foto ONVIF.
Todo verificado contra cámaras reales salvo donde se indica.

| Puerto | Protocolo | Para qué | Estado en este firmware |
|---|---|---|---|
| UDP 37810 (multicast 239.255.255.251) | DHIP | descubrimiento, inicialización | ✅ |
| TCP 37777 | DVRIP | login + JSON-RPC (toda la configuración) | ✅ |
| TCP 554 | RTSP | vídeo directo, reproducción, archivos SD | ✅ |
| TCP 80 | HTTP | web / CGI | ❌ acepta la conexión pero nunca responde |
| UDP 5050 | DVRIP binario (descubrimiento antiguo) | — | la cámara emite anuncios |

---

## 1. DHIP (UDP 37810) — sin login

### Formato de paquete
```
20 00 00 00 'D' 'H' 'I' 'P'   00×8   LEN(u32 LE) 00000000   LEN(u32 LE) 00000000   JSON + 00
```
- 32 bytes de cabecera. `LEN` incluye el **byte nulo final**: la cámara real termina el JSON en `\0`.
  ConfigTool **ignora** respuestas sin ese `\0` (nos pasó con la cámara falsa).
- Las peticiones a una cámara concreta llevan `"mac"` en el nivel superior del JSON; solo responde esa.
- `"uni": 1` en `params` → la cámara responde **unicast** al emisor (si no, multicast).
- La cámara **ignora en silencio** peticiones mal formadas o métodos desconocidos (no hay error), y deja
  de responder un rato ante ráfagas → espaciar peticiones ~1 s.

### Descubrimiento
```json
{"method":"DHDiscover.search","params":{"mac":"","uni":1}}
```
Respuesta `client.notifyDevInfo` con `deviceInfo`: `DeviceType`, `SerialNo`, `IPv4Address{IPAddress,SubnetMask,DefaultGateway,DhcpEnable}`,
`Version`, `Vendor`, `Init`, `Port` (37777), `HttpPort`…

`Init` es un campo de bits; **los 2 bits bajos**: `1` = sin inicializar, `2` = inicializada, `0` = no soporta.
(Vistos: 1157 → sin inicializar; 1158/1162 → inicializada.)

Con cable **y** WiFi activos la cámara tiene dos IPs y a veces solo responde una de ellas → identificar por
número de serie, no por MAC/IP.

**192.168.1.108 es la IP de fábrica (fallback) de Dahua** y la conservan varias cámaras a la vez → nunca
identificar una cámara por esa IP.

### Inicialización (poner contraseña de admin)
1. `{"mac":M,"method":"Security.getEncryptInfo","params":{"uni":1}}`
   → `client.notifyEncryptInfo {"asymmetric":"RSA","pub":"N:<hex>,E:010001","cipher":["AES"]}` (RSA-2048)
2. `{"id":1,"mac":M,"method":"DevInit.account","params":{"cipher":"AES-128","content":C,"salt":S,"uni":1}}`
   - clave AES: **16 bytes aleatorios** (binarios)
   - `salt` = RSA-PKCS#1 v1.5(clave AES), en **hexadecimal** (512 caracteres)
   - `content` = base64(AES-128-**ECB**(texto, relleno con ceros)), donde el texto es exactamente:
     ```
     { "Mail" : "correo@ejemplo", "name" : "admin", "pwd" : "Contraseña" }\n
     ```
   → `client.notifyDevInit {"result": true}`
3. ConfigTool envía después `DevInit.access` (mismo cifrado). **No es necesario** para poner la contraseña.

Reglas de contraseña (de `userManager.getCaps`): 8–32 caracteres, al menos 2 tipos de
{números, minúsculas, mayúsculas}; ConfigTool además rechaza `' " ; : &`.

**Cómo se averiguó:** `tools/fake_cam.py` hace que un PC se anuncie como cámara sin inicializar con una
clave RSA propia; ConfigTool cifra con esa clave y el contenido se puede descifrar.

#### ConfigTool y las máscaras /22
ConfigTool (Windows) dice "otro segmento de red" y **no envía nada** si la red no es /24, aunque PC y
cámara estén en la misma subred /22. Solución si se usa ConfigTool: poner temporalmente la interfaz del PC
con máscara 255.255.255.0. `imou init` no tiene este problema (va por multicast y MAC).

---

## 2. DVRIP (TCP 37777) — login y JSON-RPC

### Login
1. Enviar 32 bytes: `a0 01 00 00` + 20×`00` + `05 02 01 01 00 00 a1 aa`
   → cabecera `b0 00 …` + texto `Realm:Login to <hex>\r\nRandom:<n>\r\n\r\n`
2. Enviar `a0 05 00 00` + LEN(u32 LE) + 16×`00` + `05 02 00 08 00 00 a1 aa` + HASH, con
   ```
   gen2 = MD5u(user:realm:pwd)
   HASH = user + "&&" + MD5u(user:random:gen2) + MD5u(user:random:gen1(pwd))
   ```
   `MD5u` = MD5 en hexadecimal mayúsculas; `gen1` = MD5 comprimido a 8 caracteres (ver `dvrip.gen1_hash`).
3. Respuesta: cabecera de 32 bytes. Bytes 8–9 = código (`00 08` OK, `01 00` contraseña mala — bytes
   28–29 = intentos restantes —, `01 04` bloqueada, `01 11` sin inicializar…). Bytes 16–19 = SessionID.

Bloqueo: `General.LockLoginTimes` = 5 intentos, `LoginFailLockTime` = 300 s.

### Llamadas JSON-RPC
```
f6 00 00 00  LEN  ID  00000000  LEN  00000000  SESSION  00000000   + JSON
```
(todos u32 little-endian). JSON: `{"method","params","id","session"[,"object"]}`.

- **Servicios con instancia**: primero `<servicio>.factory.instance` / `.factory.create` → `result` es un
  entero (id de objeto), y las llamadas siguientes llevan `"object": id`.
- `<servicio>.listMethod` devuelve los métodos de cada servicio (introspección por servicio; el
  `system.listService` global no existe en este firmware).
- Keepalive: `global.keepAlive {"timeout":60,"active":true}`.
- Notificaciones (eventos) llegan como mensajes sin `id` por el mismo socket.

### Configuración
`configManager.getConfig {"name": N}` → `params.table`;
`configManager.setConfig {"name": N, "table": T, "options": []}`.
Lista de secciones que existen en esta cámara: `imou config list` (52). Ver `docs/API.md`.

---

## 3. RTSP (TCP 554)

Autenticación digest (realm = el mismo `Login to <hex>` del login DVRIP).

| Uso | URL |
|---|---|
| Directo, flujo principal (2560×1440 H.265) | `rtsp://IP:554/cam/realmonitor?channel=1&subtype=0` |
| Directo, flujo secundario | `…&subtype=1` |
| Reproducción por intervalo | `rtsp://IP:554/cam/playback?channel=1&subtype=0&starttime=AAAA_MM_DD_HH_MM_SS&endtime=…` — **sin `subtype=0` da 404** |
| Archivo de la microSD | `rtsp://IP:554/mnt/sd/AAAA-MM-DD/001/dav/HH/HH.MM.SS-HH.MM.SS[M][0@0][0].dav` (ruta de `mediaFileFind`) |

Las horas de reproducción son las de la cámara (su zona horaria configurada).

### Grabar sin ffmpeg (`imoulocal/rtsprec.py`)
- SDP: principal **H.265** (pt 98, `sprop-vps/sps/pps`), secundario **H.264** (pt 96, `packetization-mode=1`),
  audio **AAC-LC 16 kHz mono** (`MPEG4-GENERIC`, `AAC-hbr`, `config=1408`). Fotograma clave cada 2 s.
- Transporte `RTP/AVP/TCP;interleaved`, digest con el mismo nonce para todas las peticiones.
- `RTP-Info` da `rtptime=0` en ambas pistas: la cámara empieza las marcas RTP en 0 → audio y vídeo sincronizados.
- Se depaquetiza (RFC 6184 / 7798 / 3640) y se multiplexa a MPEG-TS (H.265 0x24, H.264 0x1B, AAC ADTS 0x0F).
- Archivos de la SD: llegan **a velocidad real**. `Scale` se ignora y con `Speed` la cámara no envía nada.
  Al acabar el archivo deja de enviar **sin cerrar** la conexión → fin por tiempo de espera.
- Las grabaciones usan la **hora local de la cámara**: los intervalos de búsqueda deben calcularse en su zona,
  no en la del PC.

---

## 4. Lo que NO funciona (o no se ha conseguido) en este firmware

- HTTP/CGI (puerto 80): no responde salvo ONVIF y `/onvifsnapshot/...`. `SupportCGICfg: false`.
- La foto ONVIF usa digest con `qop=auth`; el manejador digest de `urllib` provoca `400 Bad Request` en
  los firmwares 16.R/17.R → `onvif.http_get_digest` lo hace a mano.
- `fileManager`/`FileManager.downloadFile|downloadPiece`: existen pero devuelven `internal error` con
  todos los parámetros probados → descargar grabaciones por RTSP.
- `log.startFind`: `internal error` con las condiciones probadas.
- `snapManager.snapshot` devuelve `true` pero no la ruta → capturas por RTSP.
