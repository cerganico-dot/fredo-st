# Fredo ST — arquitectura abierta y roadmap comunitario
Fecha: 29/12/2026. Propuesta de ingeniería, no declaración de disponibilidad comercial.

## Objetivo
Alternativa de producción remota independiente, autohospedable y modificable por la comunidad. Inspirada en capacidades públicas de LiveU y TVU, no en su código, interfaces, marcas ni protocolos propietarios. Conservar GPLv3 del repositorio y auditar cada dependencia antes de distribuir.

## Benchmark público
- [LiveU LU300S](https://www.liveu.tv/products/create/lu300s): hasta seis conexiones, 30 Mbps; [ficha técnica](https://www.liveu.tv/wp-content/uploads/2021/07/LU300S_Datasheet-2.pdf), SDI/HDMI, H.264/HEVC, 1080p50, 4K y modo anunciado desde 0,3 s. [LU800](https://www.liveu.tv/products/create/lu800): hasta 14 enlaces y 60 Mbps, multicámara.
- [TVU One](https://www.tvunetworks.com/products/one-4k-live-video-encoder/): hasta 12 enlaces, Starlink/celular/Wi-Fi/Ethernet, latencia anunciada desde 0,3 s según condiciones; [TVU Anywhere](https://www.tvunetworks.com/es/products/tvu-anywhere/) para móvil.
- [LiveU LU-Smart](https://www.liveu.tv/products/create/lu-smart), [Audio Connect](https://www.liveu.tv/es/products/produce/audio-connect), [retorno de video](https://www.liveu.tv/es/products/produce/retorno-de-video); TVU dispone de [talkback](https://www.tvunetworks.com/es/tips/how-to-use-voice-over-ip-tvu-anywhere-mobile-broadcast/) y [retorno de video](https://www.tvunetworks.com/tips/return-video-feedback-tvu-anywhere-live-broadcast/). Son referencias de funciones, no garantías comparables con medidas propias.

## Arquitectura propuesta
1. Transmisor: cámara Android/iOS o archivo; después captura SDI/HDMI Linux/Windows según hardware. H.264/AAC inicialmente, HEVC opcional.
2. Transporte: [libsrt](https://github.com/Haivision/srt) (MPL-2.0), [BELABOX SRTLA](https://github.com/BELABOX/srtla) (AGPLv3+) para caminos independientes; RIST ([librist](https://code.videolan.org/rist/librist)) como alternativa, no aprobada aún para HD30.
3. Receptor: proceso SRTLA y receptor SRT cifrado, FFmpeg/TS local y salida OBS/SDI cuando esté integrada. Evaluar [go-irl](https://github.com/e04/go-irl) y [go-srtla](https://github.com/e04/go-srtla) (AGPLv3) como adaptadores, no sustituir sin pruebas equivalentes.
4. Android: evaluar [Bond Bunny](https://github.com/dimadesu/bond-bunny) (AGPLv3), proxy SRT a SRTLA con Wi-Fi/celular/Ethernet. Permite probar el transporte manteniendo Larix temporalmente. [Moblin](https://github.com/eerimoq/moblin) (MIT) iOS y [Moblink](https://github.com/eerimoq/Moblink) (MIT) para teléfonos adicionales. Larix no constituye componente abierto del producto final.
5. Control: panel propio con enlace individual, bitrate, RTT, pérdida, retransmisiones, buffer, estado, alarmas, permisos y telemetría opt-in. API documentada; separar panel de plano multimedia.
6. Intercom/IFB/retorno: evaluar WebRTC/Opus y servidor [LiveKit](https://github.com/livekit/livekit) (Apache-2.0); voz productor-cámara y retorno programa con autenticación, prioridad de audio, mix-minus y pruebas de latencia independientes. No exigir servicio SaaS.
7. Seguridad: claves por sesión, rotación, autenticación/revocación por dispositivo, firewall mínimo, TLS para gestión, nunca publicar señales ni claves. Verificar enlace y NAT; IPv6 directo opcional; si ambos extremos están detrás de CGNAT, puede requerirse un relay accesible. No contratar infraestructura sin autorización.

## Perfiles
- LIVE: 1080p50 si la fuente lo admite; objetivo inicial <1 s en LAN e investigar 0,3–1 s con red favorable. A/B 200/400 ms, monitoreo de plazos de retransmisión y pérdida real. Durante corte total superior al buffer no se puede garantizar simultáneamente continuidad, baja latencia y cero pérdida.
- PROTEGIDO: almacenamiento temporal y recuperación, retardo configurable según interrupción y capacidad; audio/video exactos dentro de un presupuesto de recuperación explícito. Mostrar alarma de degradación y no ocultar pérdidas.
- STORE & FORWARD: grabación local, recuperación posterior y reenvío autorizado. No confundir con señal en vivo.

## Estado comprobado y puertas de aceptación
Consultar [PROJECT_STATUS.md](PROJECT_STATUS.md) antes de repetir pruebas. LAN física: usuario confirmó cámara y audio y estimó ~1 s a 200 ms; no prueba 1080p50 ni pérdida cero. SRTLA protegido WAN: 90.000/90.000 cuadros, 30 min, 10 fallos en dos rutas lógicas, no ISP físicos independientes. CI Windows QC validó detectores con fixtures; falta auditar captura real. 
1. Revisar [resultado de IA externo](https://github.com/cerganico-dot/quantedge-dev-agent/actions/runs/52533256811) como propuesta no confiable, nunca ejecutar código de modelo sin revisión.
2. Prueba real de Bond Bunny + Samsung + receptor SRTLA autenticado, sobre Wi-Fi y celular simultáneos; confirmar contadores de ambas rutas y origen de cada una. Primero 720p30, después 1080p50. Comparar corte alternado, instante de recuperación, RTT, bitrate, audio, PTS y IDs de cuadros.
3. Fuente numerada: 30 min 1080p50 = 90.000 cuadros; comparar emisor/receptor, PTS, hashes cuando fuente comparable y PCM/audio. Contador de FFplay solo mide descartes de visualización. Registrar perfil, hardware, topología, condiciones, retraso p50/p95/máx, duplicados, errores y resultado por prueba. Rechazar pérdida no declarada y falsos éxitos.
4. Prueba de captura SDI/HDMI real; interfaz de operación; voz y retorno independientes en WAN. No declarar paridad con marcas ni producción lista hasta superar puertas.

## Comunidad
Propuesta: mantener módulos con interfaces explícitas, código fuente y scripts de compilación reproducibles, documentación ES/EN, pruebas con material sintético, issues, contribuciones por PR, revisión humana, changelog, política de seguridad y manifiesto de dependencias/versiones/licencias. No relicenciar el núcleo sin autorización; preservar avisos y obligaciones de componentes (especialmente AGPL/MPL) y revisar compatibilidad antes de empaquetar. Publicar releases con checksums y origen. No prometer soporte continuo ni hardware gratuito.
IA externa: solo modelos gratuitos, datos públicos/sintéticos y revisión humana; GitHub Actions para computación. No cambiar cadencia ni crear servicios pagos.
