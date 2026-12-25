# Fredo ST: ensayo con archivo de video, sin SDI

Este es un **laboratorio preproducción**; no requiere cámara, capturadora SDI ni señal real. Los dos procesos son independientes; el emisor usa un archivo local autorizado y el receptor escribe un TS por calendario de playout. La normalización previa H.264 HD 1080p50 + AAC estéreo 48 kHz produce una referencia. Si no hay audio, agrega silencio. El emisor lee segmentos de un segundo a ritmo real de captura, con journal, ACK verificado, reconexión y reenvío. No reproduce un archivo tan rápido como la red permite (salvo la recuperación del atraso, limitada por pacing). Se compara la referencia normalizada, no los bits del original ni la exactitud perceptual de la transcodificación. No prueba codificación en vivo, SDI, genlock ni salida broadcast. El receptor verifica cada segmento durante la sesión y efectúa FFmpeg QC de frames/PTS/audio **al finalizar**, escribe un archivo a tiempo de playout, no una salida SDI ni un reproductor en pantalla en vivo.

## Requisitos

- Preferido: dos equipos Ubuntu Linux 24.04, Python 3, FFmpeg (libx264/AAC), libsrt con GnuTLS, upstream BELABOX SRTLA fijado a commit, herramientas de red. Un equipo emisor con el archivo y acceso Starlink/4G, otro receptor Linux con IP IPv4 alcanzable por UDP y acceso administrado.
- Windows: WSL2 con Ubuntu 24.04 puede ejecutar binarios Linux, pero no se verificó en Windows/WSL y su NAT predeterminado puede esconder ambas NIC y usar solo una ruta. Para primer test de CPU/archivo usar una sola ruta; **no acreditar bonding físico** si WSL no ve dos interfaces y dos rutas de salida. Mirrored networking en WSL exige Windows compatible, configuración/firewall local y comprobación de rutas; no se afirma que funcione. Si no cumple, usar Linux nativo en el emisor (USB live o equipo separado, sin cambiar disco). Ubuntu remoto receptor, no WSL NAT expuesto a Internet. No instalamos ni modificamos la PC del usuario.
- Red: IPs fuente IPv4 asignadas a dos adaptadores, una Starlink y otra 4G/5G; rutas por origen independientes. Tener dos adaptadores no implica que se usen los dos. Comparar primero cada ruta por separado. El destino debe poder recibir UDP 5000 de ambos enlaces (CGNAT del emisor no impide necesariamente conexión saliente; CGNAT del receptor puede impedir entrada). En red de prueba controlada, abrir solo UDP 5000 al receptor desde IPs públicas autorizadas; limitar UDP del puerto sender local 5002 al loopback; no publicar sin aislamiento. SRTLA registra grupos pero no ofrece autenticación de dispositivo de producción; la capa SRT es cifrada AES-256, no sustituye firewall/identidad.
- Sincronizar relojes UTC por NTP (medir <100 ms antes de armar, ideal <20 ms; diagnóstico `timedatectl status`, `chronyc tracking` si está instalado). Misma hora de arranque Unix acordada; el plazo se convierte a reloj monotónico. Sin sincronización solo se puede afirmar integridad de archivo, no latencia real.
- Empezar 10–30s, D35 fijo, no contenido privado. Dejar espacio local suficiente para referencia + SQLite receptor completo + WAL y resultado, >=1GB para una prueba de 120s; journal del emisor acotado por `--retention-mib`. Los workdirs son nuevos y privados, no reutilizarlos. La prueba no elimina medios no ACK; ante rechazo de retención informa gap. No garantiza supervivencia a caída de energía. Usar un video propio o autorizado; nunca traer material de fuentes externas.

## Preparación en ambos equipos (comandos Linux)

```bash
sudo apt-get install -y ffmpeg iproute2 build-essential util-linux libsrt-gnutls-dev libgnutls28-dev nettle-dev pkg-config git
git clone --branch lab/file-source-operator-20261225 https://github.com/cerganico-dot/fredo-st.git
cd fredo-st
git clone --no-checkout https://github.com/BELABOX/srtla.git /tmp/fredo-file-srtla
git -C /tmp/fredo-file-srtla checkout --detach 37862da3d0c13b46956efd3f88877053293d97d6
make -C /tmp/fredo-file-srtla -j2
g++ -std=c++17 -shared -Wl,--no-undefined -fPIC -O2 lab/srt_stream_shim.cpp -o /tmp/fredo-file-srt.so $(pkg-config --cflags --libs srt)
```

Emisor: normalizar un video local. Si no dura 30s elegir 10–120 segundos que sí existan.

```bash
python3 lab/file_source_trial.py prepare --input /ruta/video-propio.mp4 --seconds 30 --work ./trial-ref
```

Copiar únicamente `trial-ref/manifest.json` al receptor por canal autorizado, no el video ni la clave. Contiene huellas y timestamps; mantener privado. Para comprobar rutas del emisor (reemplazar IPs reales; no ejecutar cambios globales de rutas):

```bash
ip -br -4 addr
ip route get IP_RECEPTOR from IP_STARLINK
ip route get IP_RECEPTOR from IP_4G
```

Los dispositivos/gateways deben coincidir con lo esperado. Si coinciden entre sí, no armar prueba dual; configurar policy routing con administrador, no aplicar comandos genéricos que puedan cortar acceso de la PC. Confirmar que ambos ISP tienen salida pública independiente con herramientas aprobadas por operador. El harness rechaza selección de la misma interfaz en modo dual, salvo CI loopback (solo direcciones de loopback).

## Prueba

Generar una clave efímera aleatoria de 40 caracteres **fuera del chat** (por ejemplo `openssl rand -hex 20` en el equipo, copiar por canal local seguro); ingresar la misma clave en ambos terminales sin echo:

```bash
read -rsp 'Clave Fredo de prueba: ' FREDO_TRIAL_KEY; export FREDO_TRIAL_KEY; echo
```

Acordar un timestamp Unix de arranque a por lo menos 60s en el futuro (uno solo, comunicar el número al otro operador): `echo $(($(date +%s)+90))`. Reemplazar START por el número **idéntico** en ambas terminales. Ejecutar receptor primero:

```bash
python3 lab/file_source_trial.py receive --work ./rx-01 --manifest ./manifest.json --srtla-dir /tmp/fredo-file-srtla --shim /tmp/fredo-file-srt.so --listen-port 5000 --local-port 5001 --start START --delay 35
```

Emisor (reemplace IP_RECEPTOR/IP_STARLINK/IP_4G):
```bash
python3 lab/file_source_trial.py send --work ./tx-01 --manifest ./trial-ref/manifest.json --reference ./trial-ref/reference.ts --srtla-dir /tmp/fredo-file-srtla --shim /tmp/fredo-file-srt.so --local-port 5002 --remote IP_RECEPTOR --remote-port 5000 --path IP_STARLINK --path IP_4G --start START --delay 35 --rate 1.65 --retention-mib 128
```

Baseline por ruta: mismas dos órdenes, nuevo workdir y nuevo START, emisor con solo `--path IP_STARLINK`, repetir después con solo 4G. Comparar logs SRTLA + `routes.json`, `sender-summary.json`, `receiver-summary.json`: cantidad de ACK, bytes en cola, alarma de gap, integridad, demora de llegada, margen y demora de liberación; no presumir uso simultáneo solo por haber registrado IPs. Para certificar tráfico por NIC medir contadores por interfaz propios (por ejemplo `ip -s link show dev INTERFAZ` antes/después) en interfaz aislada, o capturar exclusivamente estadísticas del tráfico hacia IP/UDP receptor. No guardar paquetes reales ni publicar contenido/IPs. Mirar resultado al terminar: `ffplay ./rx-01/received.ts` (archivo recuperado, no salida live). Para desacoplar telemetría de contenido, compartir únicamente las métricas sanitizadas y las conclusiones; no la clave ni medios.

**Gate físico inicial:** igualdad exacta TS/frames/audio+PTS con referencia, 0 gaps, todos segmentos ACK, 0 pendientes, margen >=5s, último atraso de llegada <=2.5s, reloj sincronizado, evidencia de ruta. Para test interrupción real, preferir video 80s, D35 y 19s corte ambas rutas, 6s de una, con operador autorizado en la red de prueba fuera de producción y sin desconectar el canal de administración. Registrar hora real de inicio/restauración de cada corte y verificar métricas. Si no cumple, no subir a 30 minutos ni marcar listo. Capacidad sostenida < tasa fuente significa alarma; 35s de buffer no crea ancho de banda. Probar primer enlace individual, segundo, dual, caída de cada uno, ambas, y retención limitada con una decisión de abortar. No imponer un corte a una conexión que el operador necesite. Finalizar `unset FREDO_TRIAL_KEY`; conservar archivos únicamente según política de prueba. No publicar puertos ni operar en producción.

## Resultado automatizado verificado 25/12/2026

Linux Ubuntu 24.04 CI gratuito, namespace sin Internet durante el envío, fuente MP4 generada sintética y silenciosa, normalizada a HD 1080p50 AAC estéreo. **Dos procesos separados** invocando exactamente el CLI de operador; una dirección fuente y dos direcciones loopback. No prueba uso simultáneo de dos NIC físicas, interrupciones ni WAN.

[Run 51847410408](https://github.com/cerganico-dot/fredo-st/actions/runs/51847410408), job 160292052554, commit 19944e71320cff3c618ac4daa47a64d5e30968de, artifact 17873095240, [resumen verificado](evidence/2026-12-25-file-source-operator.json). **PASS 2/2.**

| Métrica | Una dirección loopback | Dos direcciones loopback |
|---|---:|---:|
| Cuadros 1080p50 | 500/500 | 500/500 |
| Audio frames/packets | 470/470 | 470/470 |
| Muestras PCM por canal | 481.280 exactas | 481.280 exactas |
| SHA TS / hash frames, audio y PTS | idénticos | idénticos |
| ACK duraderos | 10/10 | 10/10 |
| Pendientes/alarma | 0/ninguna | 0/ninguna |
| D fijo | 15s | 15s |
| Margen mínimo | 13.199s | 13.328s |
| Atraso de llegada final | 0.603s | 0.602s |
| Máxima tardanza de liberación | 1ms | 2ms |
| Cola máxima | 1.0998MB | 1.0998MB |

El primer run 51847124493 también aprobó integridad 2/2; el segundo añadió el gate de margen mínimo >=5s, atraso final <=2.5s, y conteo PCM explícito. Los alarms de continuidad y rechazo de capacidad están separados: si el TS termina exacto pero el margen/atraso no alcanza el criterio, el CLI devuelve error de admisión (no borra ni disfraza resultado). La anterior prueba de capacidad 80s sí incluyó cortes, recuperación y retención; no trasladar automáticamente a estas pruebas de endpoints físicos. No se usó la PC de Fran, no se usó SDI ni se abrió acceso público.
