# Fredo ST — laboratorio intercom / IFB

**Estado experimental, no producción.** Este prototipo prueba señalización autenticada y roles por dispositivo. El audio es una señal de prueba sintética de baja amplitud; no accede al micrófono, no graba y no envía audio a un servidor. El navegador negocia transporte WebRTC DTLS-SRTP punto a punto, sin STUN/TURN externo.

Director: inicia intercom bidireccional a cámara o IFB unidireccional a talento. Cámara: contesta al director; talento: sólo recibe, no posee pista local ni botón de emisión. El servidor deriva la identidad del token, exige una sesión de oferta/respuesta coherente, limita colas y rechaza SDP sin DTLS-SRTP, video, rutas prohibidas y direcciones incompatibles. El servidor no recibe una pista de audio ni registra SDP o credenciales. El SDP es una política de laboratorio, no un firewall de medios contra un cliente hostil.

## Ejecutar en una computadora local
- Python 3.11+.
- Configurar `FREDO_DEVICES_JSON` con tres identificadores de dispositivo únicos y tokens aleatorios de 32+ caracteres (generarlos localmente con `secrets.token_urlsafe(32)`). Estructura: `{"director-01":{"role":"director","token":"<token aleatorio>"},"camera-01":{"role":"camera","token":"<otro token>"},"talent-01":{"role":"talent","token":"<otro token>"}}`. No almacenar ni compartir estos tokens en repositorio o logs.
- Ejecutar `python intercom/server.py` y abrir http://127.0.0.1:8080/ en dos pestañas. Dar a cada una su token; en director elegir un destino y Conectar. Los botones de prueba activan un tono virtual, el elemento remoto se mantiene silenciado para no reproducirlo en altavoces.
- Para pruebas automáticas: `pip install playwright==1.51.0`, `python -m playwright install chromium`, `python intercom/acceptance.py`. Se crean credenciales efímeras en memoria y dos clientes reales Chrome, y se comprueba DTLS, paquetes RTP, dirección y controles. No se muestran tokens ni SDP en resultados.

## Límites de seguridad
El servicio escucha solamente en 127.0.0.1; HTTP local no sirve como señalización segura en Internet. No hay control de micrófono real, intercom multipunto, autenticación y revocación persistentes, límites WAN, prioridad/latencia sobre Starlink/5G, TURN autenticado ni integración con SRTLA. No publicar el puerto directamente ni reutilizar credenciales. Para WAN se requerirán HTTPS/WSS, autorización por dispositivo, revocación inmediata, verificación de pares, pruebas independientes y control de acceso persistente. Esta rama no cambia el servicio principal ni pretende certificar seguridad de producción.
