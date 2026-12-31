# Fredo ST · receptor web experimental 0.1

Objetivo: una fuente MP4 o patrón sintético, ingreso SRT AES-256 en loopback, salida fMP4 en dos navegadores autenticados (PC y tableta). No es bonding ni WebRTC; el transporte hacia el navegador es HTTP y se protege mediante HTTPS en una red privada. No se promete latencia inferior a 1 s. El navegador debe admitir MSE H.264/AAC. No hay reproducción de material de terceros en las pruebas: el patrón y el tono son generados localmente.

## Windows (PowerShell)

Requisitos: Python 3 y FFmpeg con SRT, libx264 y AAC en PATH. El MP4 debe tener audio y video. Abrí PowerShell dentro de esta carpeta:

```powershell
python .\server.py
# O bien, para un video propio:
python .\server.py 'C:\videos\MiVideo.mp4'
```

Abrí http://127.0.0.1:8765/ en la PC. Usuario `fredo`, contraseña aleatoria mostrada por el servidor. Pulsá Conectar y, si el navegador bloquea el sonido, reproducir dentro del video. No pegues la contraseña en chats ni enlaces.

### Tableta 5G

Usá una red Tailscale privada (PC y tableta vinculadas a la misma tailnet, con autorización de esos equipos); el servidor HTTP escucha únicamente en localhost. En otra PowerShell, comprobá `tailscale status` y `tailscale serve status`. Si ya hay un servicio HTTPS en esa PC, no lo sobrescribas. En una PC sin configuración Serve existente, ejecutá `tailscale serve --bg http://127.0.0.1:8765` y seguí las instrucciones si requiere habilitar HTTPS. Abrí en la tableta la URL HTTPS que imprime. No uses Funnel, no abras puertos del router. Apagá Wi-Fi en la tableta, confirmá 5G y conectá Tailscale. Usá el mismo usuario y contraseña del proceso. Al terminar, detené el servidor con Ctrl+C; si configuraste Serve exclusivamente para Fredo, desactivalo con `tailscale serve --https=443 off`. Si no hay 5G directo, un hotspot celular sirve para la prueba, pero se anota esa topología.

## Evidencia a registrar

- Dos IDs distintos, activos y con cuadros decodificados; reconexiones y cuadros descartados reportados por cada navegador. Métricas autoinformadas, no prueba de pérdida de paquetes SRT ni de todos los cuadros de origen.
- Buffer de video no equivale al retardo total. Para medir retardo cámara-pantalla se necesita un reloj o marcador en la fuente y medición independiente. Patrón sintético permite verificar movimiento y sonido, no latencia exacta.
- Una sesión que se desconecta vuelve a pedir init y último fragmento. Si cliente se queda atrás, la sesión se corta explícitamente; no garantiza reproducción sin saltos. Si se corta la fuente, hay que reiniciar el proceso.
- CI ejecuta dos clientes HTTP y dos navegadores de escritorio. No sustituye la prueba en equipo físico y 5G.

Ruta privada HTTPS: https://tailscale.com/docs/reference/tailscale-cli/serve

## Alternativa: WireGuard servidor en router (Android cliente 5G)

Sin Tailscale. Identificá la IPv4 LAN de la PC y la IPv4 exacta del túnel de Android. Ejemplo (reemplazar los valores): `python .\server.py --bind 192.168.1.161 --allow 10.9.0.2`. Abrí `http://192.168.1.161:8765/` en ambos dispositivos. Windows Firewall debe permitir TCP 8765 únicamente de la IP autorizada, red Privada; no abras el router. Si el router hace SNAT, habrá que identificar su IP de origen antes de autorizarla. HTTP está cifrado por WireGuard en el tramo 5G-router, no en router-PC; válido únicamente para prueba en LAN confiable. La protección de aplicación usa contraseña aleatoria y lista de IP exactas. No exponer públicamente; detener con Ctrl+C y eliminar la regla temporal de firewall.

## Selección de bitrate

`python server.py --bitrate-mbps 4` (valores enteros de 4 a 22, por defecto 4). CBR de video H.264 720p30, nivel 4.1, con audio y encapsulado adicionales. El panel muestra objetivo y flujo fMP4 generado aproximado, no ancho de banda disponible ni tráfico de VPN. Cambiar requiere reiniciar transmisor. Cada receptor recibe la señal completa; la salida total depende de los receptores remotos. No es bitrate adaptativo aún.

## Panel de operación

Abrí `http://IP_PC:8765/operator` desde la misma PC del servidor. El panel muestra fuente, bitrate objetivo, bitrate codificado estimado, IP, buffer, cuadros, descartes y reconexiones de cada navegador. Solo el origen local del servidor (además de autenticar contraseña y token de control) puede aplicar cambios; el receptor Android tiene acceso de vista solamente. Configuraciones: 4–22 Mbps, 720p30 o 1080p30, preset ultrafast/veryfast/fast, H.264/AAC CBR. Aplicar reinicia FFmpeg/SRT, el archivo vuelve al inicio y los navegadores intentan reconectarse. No es un cambio sin cortes. Estimación de bitrate por duración nominal GOP; no mide ancho de banda de la red ni latencia total.

## Broadcast Full HD

El formato predeterminado ahora es 1080p29.97. Opciones de operación: 1080p29.97 (30000/1001), 30, 50, 59.94 (60000/1001) y 60, con 720p30 de respaldo. Se usa H.264 Main nivel 4.2, AAC, GOP de ~0.5 s, 4–22 Mbps CBR. `--format 1080p60 --preset ultrafast` selecciona el perfil al inicio. Cambiar en el panel reinicia la señal. Una fuente de menos fps no adquiere movimiento genuino al subir la salida (duplicación/retiming). Las pruebas de software no garantizan que la CPU del PC ni el enlace 5G sostengan 60 fps en vivo. Bond Bunny es un emisor SRTLA Android externo, candidato para la siguiente prueba de bonding; no es parte del receptor web ni se incluye su código.
