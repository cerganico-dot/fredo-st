# Fredo ST — Edge / Core, validación MAIN

Este paquete usa las mismas clases Node, Route y Control de Fredo ST
multicanal, no es otro motor. El manifiesto one.json habilita un solo MAIN.
El manifiesto sample.json habilita seis rutas con las mismas clases.
No reemplaza el software de la prueba móvil anterior.

## Inicio en Windows

Requisitos: Python 3, FFmpeg con libsrt y libx264 en PATH. FFplay es opcional
para visualizar el video en vivo. Extrae todos los archivos en una carpeta.
Doble clic en Iniciar-FredoST.cmd solo para laboratorio local. Elige un MP4 explícito; si el archivo no existe, se informa y no se sustituye. Un MP4 sin audio recibe silencio estéreo. El modo patrón requiere seleccionarlo expresamente.

El panel abre http://127.0.0.1:8780/ (operator y clave aleatoria en consola).
La ventana FFplay muestra la salida UDP local del receptor si está instalado;
alternativamente abre en VLC udp://@:12345. El receptor guarda captura TS.
El archivo report.json en la carpeta run-FECHA contiene datos reales TX/RX.
Ctrl+C finaliza; límite 10 minutos. No hay transmisión fuera del equipo en
modo demo. Reserva unos 500 MB de disco por cada ruta de 4 Mbps/10 min.
Si un puerto está ocupado, cierra solo el Fredo anterior o usa
python deploy.py demo --port 8781 --srt-port 23111 --preview-port 12346 --preview --browser

## Entre dos equipos Windows/Linux

En Core, con la dirección privada real de Edge (ejemplo 192.168.1.162):
python deploy.py setup --core-ip 192.168.1.161 --edge-ip 192.168.1.162 --out sesion

Esto genera CORE_A.json y EDGE.json con claves AES-256 y tokens locales,
distintos por sesión. Copia la carpeta de código a Edge y exclusivamente
EDGE.json por un canal seguro. El archivo CORE_A.json queda en Core.
No publiques ninguno. Cambia el ejemplo de IP por la dirección real.
El control usa HTTP privado; para WAN debe viajar por WireGuard.
En Core permite TCP 8780 y UDP 23101 solo desde la IP privada de Edge,
con el perfil de firewall correcto. No abras puertos del router.

En Core:
python deploy.py run --config sesion/CORE_A.json --preview --browser

En Edge:
python deploy.py run --config EDGE.json --video C:\videos\test.mp4 --audit-reference

En Linux se usa python3 y una ruta local propia; omite --video para patrón.
Panel Core: http://192.168.1.161:8780/. El mismo proceso de Node supervisa
TX/RX y reporta al mismo Control. Cambiar formato/bitrate reinicia solo
el emisor seleccionado; no es un cambio sin corte. Ante caída del panel
el flujo continúa con la última configuración aplicada. Con --audit-reference queda un TS emitido por el mismo codificador; compararlo con el TS recibido en cada generación. La comparación no mide latencia cámara-monitor ni retransmisiones. El modo audit consume almacenamiento adicional.

## Escalar

Edita una copia de sample.json con IP privadas reales y puertos únicos.
Cada ruta debe tener ID, key_env y destino/listener válidos. Lanza:
python deploy.py setup --manifest mi_evento.json --controller CORE_A --out sesion_multi

Cada nodo usa su propio JSON. Agregar rutas requiere regenerar la sesión
y reiniciar nodos; altas en caliente no implementadas. Se puede agrupar por
evento sin duplicar el proceso; máximo actual 64 rutas por manifiesto.
La preview UDP es local al receptor y opcional por ruta; no es una salida SDI.
No se requiere Termux, ni se incluye APK Android. La prueba física con dos
máquinas requiere ejecutarlas, no se ha realizado desde esta sesión.

## Pruebas

test_one.py ejecuta dos procesos Edge/Core independientes con FFmpeg y
SRT real, captura Full HD 29.97, preview UDP y decodificación real.
test_control.py ejecuta seis rutas, control remoto y aislamiento.
Ambas sobre una máquina Linux; no validan 4G real. Windows launcher no
ejecutado en este entorno. No se garantiza cero pérdidas: la comprobación
cuenta cuadros recibidos y decodifica una muestra, sin comparar todos los
cuadros de origen. No se incluye SDI ni bonding real por el momento.
