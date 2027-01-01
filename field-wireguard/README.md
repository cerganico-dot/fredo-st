# Fredo ST — prueba física PC + Android/5G por WireGuard

Prueba de 10 minutos. No requiere puertos públicos. PC 192.168.1.161 y Android
WireGuard 10.6.0.2 por defecto. MAIN/BUP: Android -> PC. RETURN: PC -> Android.
IFB e intercom bidireccional: audio de prueba. Todas las sesiones SRT cifradas
usan PC como listener, Android como caller, independientemente de quién transmite.
No es un reproductor ni cámara real: genera cartas y tonos de prueba,
recibe MPEG-TS a disco. Reserva espacio (~1 GB PC, ~500 MB Android).
A 4 Mbps cada video son aproximadamente 8 Mbps subida y 4 Mbps bajada en Android,
más audio, SRT, WireGuard y retransmisiones. Diez minutos pueden usar alrededor
de 1 GB de datos móviles o más. No se mide aún latencia extremo a extremo ni
ausencia de pérdida de cuadros.

1. Android: instala Termux desde https://f-droid.org/packages/com.termux/
   y ejecuta: pkg update && pkg install -y python ffmpeg curl unzip
   Mantén Termux en primer plano y sin suspensión durante la prueba.
2. PC: Python 3 y FFmpeg con libsrt y libx264 deben estar en PATH. Cierra la
   instancia anterior que use 8765. Extrae el ZIP a una carpeta.
3. En PowerShell administrador, crea reglas limitadas a la IP WireGuard:
   New-NetFirewallRule -DisplayName "Fredo campo SRT" -Direction Inbound -Protocol UDP -LocalPort 23101-23106 -LocalAddress 192.168.1.161 -RemoteAddress 10.6.0.2 -Action Allow -Profile Private
   New-NetFirewallRule -DisplayName "Fredo campo control" -Direction Inbound -Protocol TCP -LocalPort 8765 -LocalAddress 192.168.1.161 -RemoteAddress 10.6.0.2 -Action Allow -Profile Private
   Si la regla TCP existente ya está activa, no hace falta agregarla.
   No abras el router. Si la VPN enruta con NAT o Windows usa otro perfil,
   diagnostica primero; no desactives el firewall ni abras toda Internet.
4. Android: apaga Wi-Fi, enciende datos móviles y conecta WireGuard.
5. PC: doble clic Iniciar-PC.cmd. Copia la instrucción de emparejamiento
   mostrada en la consola a Termux; contiene token temporal privado, no
   pegues esa instrucción ni las claves en chats. La prueba arranca en ambos.
6. PC: abre http://192.168.1.161:8765/ con usuario operator y clave aleatoria
   mostrada en PC. Observa TX/RX y contador 6/6. Se requiere verificación
   humana de Wi-Fi apagado y 5G activo. Solo la IP remota no prueba 5G.
7. Deja correr 60 segundos con 6/6, luego desactiva MAIN desde el panel,
   comprueba que BUP, RETURN, IFB e intercom siguen y reactiva MAIN.
8. Ctrl+C primero Android y luego PC. Comparte únicamente field-report.json,
   ubicado en la carpeta field-FECHA-HORA. No contiene claves. Capturas y
   archivos de sesión permanecen localmente; elimina capturas cuando termines.
   Para retirar reglas, en PowerShell administrador:
   Remove-NetFirewallRule -DisplayName "Fredo campo SRT","Fredo campo control"
   (solo retira las reglas creadas específicamente por estas instrucciones).

Opcional: desde la carpeta extraída: python field.py pc --profile 720p30
o cambia la duración con --seconds 180. El panel permite 4–22Mbps por video,
pero mide la capacidad real antes de subir. El cambio de bitrate reinicia
esa ruta, no es adaptación continua sin cortes. Si el Android no incorpora
libsrt o libx264, el preflight aborta sin transmitir.
Renueva la clave privada de WireGuard anteriormente compartida y configura
la nueva pública en el router antes de usar la VPN para una prueba externa.

Pruebas automatizadas: test_control.py (1080p29.97, aislamiento, control y
modos SRT mixtos); test_field.py (emparejamiento y 6 rutas 720p30, dos procesos
separados en loopback). No validan dos equipos físicos ni la red móvil.
