# imou-local-control

**Un repositorio de conocimiento sobre cómo funcionan por dentro las cámaras Imou (y Dahua)**, para poder
**configurarlas a mano, en local**, sin ConfigTool, sin SmartPSS, sin la app Imou Life/DMSS, sin nube y sin
internet.

> **Lo importante de este proyecto es la documentación, no la web.** El objetivo es entender y dejar escrito
> qué protocolos hablan estas cámaras, qué mensajes aceptan, qué hace cada sección de su configuración y qué
> trampas tienen, para que cualquiera pueda gestionarlas con herramientas propias o a mano. El código
> (`imoulocal`) es una **implementación de referencia** que demuestra que lo documentado funciona; la interfaz
> web es solo un extra cómodo construido encima.

## Por dónde empezar

1. **[`docs/APRENDIZAJES.md`](docs/APRENDIZAJES.md)** — todo lo aprendido en un solo sitio, en lenguaje llano:
   cómo descubrir e inicializar una cámara reseteada, la WiFi, la hora (no tienen reloj con pila), quitar la
   nube, textos y logo, detección, luz y sirena, PTZ, qué **no** funciona aunque aparezca en la configuración,
   y las lecciones de método.
2. **[`docs/PROTOCOL.md`](docs/PROTOCOL.md)** — los protocolos byte a byte y cómo se averiguaron:
   **DHIP** (descubrimiento e inicialización por UDP, con el cifrado de la contraseña inicial), **DVRIP**
   (login y JSON-RPC en el puerto 37777, por donde pasa *toda* la configuración) y **RTSP** (vídeo, grabaciones
   de la microSD).
3. **[`docs/API.md`](docs/API.md)** — referencia de servicios, métodos y secciones de configuración
   (`NTP`, `Locales`, `MotionDetect`, `VideoWidget`, `Encode`, `PtzPreset`…), con sus valores y significado.
4. **[`docs/FIRMWARE.md`](docs/FIRMWARE.md)** — ¿se puede poner un firmware con web? (resumen: no, está firmado).

## Configurar a mano

Con lo documentado basta un cliente DVRIP para leer y cambiar cualquier ajuste. La CLI incluida permite hablar
con la cámara "en crudo", método a método, igual que lo hacen las apps oficiales:

```bash
imou discover                                             # DHIP: cámaras de la red, inicializadas o no
imou init xx:xx:xx:xx:xx:xx                               # poner la contraseña a una cámara reseteada
imou --host IP methods configManager                      # qué métodos ofrece un servicio
imou --host IP call configManager.getConfig '{"name":"NTP"}'    # leer una sección
imou --host IP config set NTP Address=192.168.1.1         # cambiar un valor (con copia previa)
imou --host IP call magicBox.getProductDefinition          # qué dice el firmware que sabe hacer
```

Cada cambio hecho así se explica en `docs/`: qué sección tocar, qué valores acepta y qué efecto tiene.

## Modelos probados

Cinco modelos (tres fijas y dos motorizadas):

| Modelo | Tipo | SoC | Firmware |
|---|---|---|---|
| Imou IPC-F42-D | fija, WiFi + cable | Fullhan FH8852 | 2.800.0000000.18.R (2024-05-24) y .17.R (2024-01-10) |
| Imou IPC-F42 | fija exterior | SigmaStar SSC327DE | 2.800.0000000.16.R (2023-11-17) |
| Imou IPC-F42FE | fija exterior con **foco y sirena** | SigmaStar SSC327DE | 2.800.0000000.16.R (2023-11-17) |
| Imou IPC-A43 | **motorizada (PTZ)** | — | 2.800.0000000.19.R (2023-12-22) |
| Imou IPC-A22E | **motorizada (PTZ)**, firmware "Lechange" | — | 2.680.0000000.13.R (2023-01-10) |

Diferencias entre modelos que la herramienta ya tiene en cuenta:

| | F42-D / F42 | F42FE | A43 | A22E |
|---|---|---|---|---|
| Configuración, vídeo, grabación, eventos | ✔ | ✔ | ✔ | ✔ |
| Foto por HTTP | ✔ | ✔ | ✔ | ✘ (se saca del vídeo) |
| Quitar el logo | ✔ | ✔ | ✔ | ✘ (lo ignora) |
| Luz al detectar persona | sin foco | ✔ (se configura; efecto real por comprobar) | — | — |
| Girar / inclinar | — | — | ✔ | ✔ |
| Posición exacta (`ptz pos`) | — | — | ✔ | ✘ (no informa de su posición) |
| Aparece en la búsqueda automática | ✔ | ✔ | a veces (se recuerda por nº de serie) | ✔ |
| Subida FTP / correo | ✘ | ✘ | sin probar | sin probar |

Todo se ha aprendido hablando directamente con las cámaras, observando su tráfico y probando con copia y
restauración; nada procede de documentación oficial.

## Extra: interfaz web

Encima de lo anterior hay una web local (`imou web`) que usa los mismos métodos documentados. **No es el
objetivo del proyecto**, sino una forma cómoda de comprobar que la documentación es correcta. Capturas hechas en el **modo demo**, con cámaras simuladas a partir de respuestas
reales grabadas y anonimizadas; pruébalo sin cámaras con `python3 tools/demo_web.py` → http://127.0.0.1:8090

| Todas las cámaras | PTZ |
|---|---|
| ![Estado de todas las cámaras](docs/img/todas.png) | ![Control PTZ](docs/img/ptz.png) |
| **Imagen y vídeo** | **Grabación** |
| ![Imagen y vídeo](docs/img/imagen.png) | ![Grabación](docs/img/grabacion.png) |
| **Zonas de detección** | **Luz y sirena al detectar** |
| ![Zonas de detección](docs/img/zonas.png) | ![Luz y sirena](docs/img/luz.png) |

## La implementación de referencia: qué hace `imoulocal`

| Tarea | Comando |
|---|---|
| Buscar cámaras en la red | `imou discover` |
| Poner contraseña a una cámara recién reseteada | `imou init MAC` |
| Interfaz web local: estado de **todas** las cámaras, vista, PTZ, grabaciones, editor y **Ajustes**: rápidos, imagen y vídeo, grabación (modo, horario, H.265+), sonido (detección, volumen), mantenimiento y avisos, subida FTP, correo, luz y sirena, imagen avanzada, seguridad (lista de IPs, cifrado), máscaras de privacidad, zonas | `imou web` (todas las cámaras, con selector; busca cámaras nuevas cada 5 min) o `imou --host IP web` → http://127.0.0.1:8080 |
| Resumen del dispositivo | `imou --host IP info` |
| Conectar a un WiFi / escanear redes | `imou --host IP wifi scan` · `wifi set SSID` · `wifi status` |
| Leer / cambiar cualquier configuración (con copia automática) | `imou --host IP config get NTP` · `config set NTP TimeZone=1` |
| Copia completa de la configuración | `imou --host IP config backup` |
| Hora | `imou --host IP time get` · `time sync` (aplica el horario de verano de la cámara) |
| Revisar todas las cámaras (hora, SD, nube, NTP…) | `imou health` (recuerda las cámaras vistas y avisa si falta alguna; código 1 si hay problemas, apto para cron) |
| Recibir grabaciones por FTP en este PC (**no funciona en los modelos Imou probados**: rechazan guardar la configuración FTP) | `imou ftpserver copias/ --allow 192.168.1.0/24` + web → Ajustes → Subida FTP |
| Recibir los correos de aviso (con foto) en este PC (**los modelos Imou probados no llegan a enviarlos**) | `imou smtpserver avisos/ --allow 192.168.1.0/24` + web → Ajustes → Correo |
| Frigate (NVR con detección local de personas) | `imou frigate -o frigate.yml` (sin probar con un Frigate real) |
| Ejecutar watch/health/download automáticamente | `imou schedule` (prepara systemd/cron; no instala nada) |
| Timelapse | `imou timelapse fotos/ --every 300` |
| Vídeo en directo en el navegador (go2rtc) | `imou go2rtc -o go2rtc.yaml` |
| Copiar ajustes entre cámaras | `imou copy-config Locales NTP --from IP --to IP2 IP3` |
| Listar grabaciones de la microSD | `imou --host IP recordings` (últimas 24 h, hora de la cámara) · `--since "2026-12-07 00:00:00"` |
| URLs RTSP (directo, reproducción, archivo SD) | `imou --host IP url live --check` |
| Foto JPEG | `imou --host IP snapshot foto.jpg` (640×480) · `--full` (2560×1440, necesita PyAV/ffmpeg) |
| Guardar vídeo con audio (sin ffmpeg) | `imou --host IP record clip.ts --seconds 30` · `--path RUTA_SD` · `--start … --end …` |
| Copiar grabaciones de la SD (copia nocturna) | `imou download copias/` (todas las cámaras; se salta las ya copiadas) |
| Eventos en directo (movimiento…) | `imou --host IP events` |
| PTZ: girar, inclinar, zoom, posiciones guardadas | `imou --host IP ptz info` · `ptz move left --seconds 1` · `ptz pos 177.1,0` (grados) · `ptz presets` · `ptz goto 1` · página "PTZ" en la web (probado en IPC-A43 e IPC-A22E) |
| Vigilar todas las cámaras: foto + registro al detectar personas | `imou watch alertas/` · `--codes SmartMotionHuman,VideoMotion` |
| Quitar el logo Imou y poner la ubicación | `imou --host IP osd --name "Terraza"` · `osd` (ver) · `osd --logo on` · `osd --time off` |
| Estado de la nube Imou / desactivarla | `imou --host IP cloud status` · `cloud off` |
| ONVIF | `imou --host IP onvif info` · `onvif profiles` |
| Usuarios, reinicio | `imou --host IP users` · `reboot --yes` |
| Explorar el API | `imou --host IP methods magicBox netApp` · `call METODO '{json}'` |

La cámara se puede indicar con `--host IP`, `--serial NUMERO_DE_SERIE` o `--mac MAC`.
La contraseña se pide por teclado o se toma de la variable `IMOU_PASS`.

## Instalación

```bash
cd imoulocal
python3 -m imoulocal.cli discover        # sin instalar: solo necesita 'cryptography'
# o bien, instalado:
pip install -e .            # comando 'imou'
pip install -e '.[video]'   # + PyAV para 'snapshot --full'
```

En Debian/Ubuntu: `sudo apt install python3-cryptography` (y `ffmpeg` para `record`).

## Primeros pasos con una cámara reseteada

```bash
imou discover                         # aparece como "SIN INICIALIZAR"
imou init xx:xx:xx:xx:xx:xx           # pide la contraseña nueva
export IMOU_PASS='...'                # para no teclearla cada vez
imou --serial NUMERO_DE_SERIE wifi scan
imou --serial NUMERO_DE_SERIE wifi set MI_WIFI
imou --serial NUMERO_DE_SERIE time get        # revisar zona horaria (de fábrica viene GMT+8)
imou --serial NUMERO_DE_SERIE config set NTP TimeZone=1   # GMT+1 (España peninsular)
imou --serial NUMERO_DE_SERIE web
```

Consejos aprendidos:
- **Activa NTP contra un servidor local** (p. ej. el router): la cámara no tiene reloj con pila y tras un
  corte de luz arranca en el año 2000. Con internet bloqueado, el `time.windows.com` de fábrica no sirve.
  `imou config set NTP Enable=true Address=192.168.0.1`
- Horario de verano europeo: `imou config set Locales DSTEnable=true DSTStart.Month=3 DSTStart.Week=-1
  DSTStart.Day=0 DSTStart.Hour=2 DSTEnd.Month=10 DSTEnd.Week=-1 DSTEnd.Day=0 DSTEnd.Hour=3`
- **No vincules la cámara a la app Imou** si la quieres local: la app la reinicializa y activa la nube.
- Tras un reset, conéctala **por cable** para inicializarla y configurar el WiFi.
- `192.168.1.108` es la IP de fábrica de Dahua y varias cámaras la comparten: identifica por serie.
- Varias peticiones seguidas sin pausa hacen que la cámara deje de responder un rato.

## Seguridad

- `imou call` se niega a ejecutar métodos peligrosos (formatear la SD, reset de fábrica, firmware,
  parámetros de arranque…) salvo con `--i-know-what-im-doing`.
- `config set` y la web guardan una copia de la sección antes de cada cambio en `local/backups/`.
- La salida oculta claves WiFi y contraseñas salvo con `--show-secrets`.
- `imou web` escucha solo en `127.0.0.1`; con `--bind 0.0.0.0` exige usuario/contraseña.

## Herramientas de investigación (`tools/`)

- `sniff_dhip.py` — graba el tráfico de descubrimiento/inicialización (p. ej. el de ConfigTool)
- `demo_web.py` — la web con cámaras simuladas (`tools/demo/fixture.json`: llamadas reales grabadas y anonimizadas)
- `fake_cam.py` — se hace pasar por una cámara sin inicializar para ver qué envía ConfigTool
  (**usa solo contraseñas de prueba**: las verás descifradas)

## Tests

```bash
python3 -m pytest tests            # o, sin pytest:
python3 tests/run_without_pytest.py
```

## Aviso y licencia

Proyecto independiente, **sin relación con Imou, Dahua ni Lechange**; las marcas son de sus dueños. Se basa en
observar el comportamiento de cámaras propias en una red local. Úsalo solo con cámaras tuyas: cambiar la
configuración puede dejar una cámara inaccesible (la herramienta hace copias antes de cada cambio y bloquea los
métodos peligrosos, pero sin garantías).

Licencia **GPL-3.0-or-later** (ver [`LICENSE`](LICENSE)).
