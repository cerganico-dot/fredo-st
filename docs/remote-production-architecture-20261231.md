# Fredo ST — arquitectura objetivo de producción remota
Fecha: 2026-12-31. Diseño de proyecto, no certificación de producción.

## Instalaciones y unidades
- Canal (facility): uno o varios nodos Fredo Core, servidores A/B independientes, cada uno con entradas/salidas de video, red y alimentación independientes donde sea viable. El plano de control mantiene inventario, eventos y rutas, sin transportar por sí mismo el video.
- Móvil de exteriores: Fredo Edge en PC/mini PC/servidor transportable. Entradas y salidas SDI mediante hardware compatible, o fuentes IP/archivo en laboratorio. Conexiones Ethernet/Starlink/4G/5G; SRT/SRTLA o RIST según prueba de interoperabilidad; Bond Bunny puede ser un emisor SRTLA Android externo, no una dependencia obligatoria.
- Los eventos (partidos) son entidades independientes identificadas por event_id, con múltiples canales y direcciones. Un nodo puede atender más de un evento solo dentro de su capacidad medida.

## Modelo de rutas por partido (ejemplo, no límite)
| Canal | Dirección | Rol | Perfil inicial |
|---|---|---|---|
| MAIN | Edge a Core A | Programa principal | 1080p29.97/30/50/59.94/60, 4–22 Mbps |
| BUP | Edge a Core B | Respaldo independiente | Configurable, preferentemente formato compatible con MAIN |
| RETURN-PGM | Core a Edge | Retorno de programa | Configurable; perfil más liviano si hace falta |
| RETURN-AUX | Core a Edge | Retorno auxiliar | Configurable |
| IFB | Core a Edge | Instrucciones y referencia audio | Audio baja latencia, mix-minus según producción |
| INTERCOM | Bidireccional | Conversación técnica/talento | Audio interactivo independiente |
| AUX/CAM | Según ruta | Más cámaras, feeds limpios, gráficos, etc. | Configurable |

Una sola ruta de red con bonding no reemplaza un BUP: el respaldo debe evitar fallas comunes (encoder, enlace, receptor, alimentación cuando sea posible). Separar audio crítico de la cola de video. El sistema deberá admitir varios streams por dirección, no una cantidad fija. No confundir multicasting lógico de receptores web con streams de contribución independientes.

## Control central
- Vista por partido: estado de cada ruta, servicio/nodo, dirección, bitrate objetivo y medido, resolución, fps, codec, RTT/retransmisiones/pérdidas por enlace, continuidad de cuadros y A/V, edad de telemetría, errores y reconexiones.
- Crear/asignar/parar rutas de manera explícita; ajustes de compresión por ruta; roles operador/viewer, credenciales por ruta y sitio, audit log, configuración versionada. No publicar secretos.
- Protección de acceso, túnel privado cuando corresponda; no abrir indiscriminadamente puertos. En producción, control separado del plano de media y autenticación cifrada extremo a extremo.
- Failover MAIN/BUP manual primero, automático después de comprobar integridad/tiempos de cambio, reloj y compatibilidad de señales; no prometer conmutación sin cortes de antemano. Mantener referencia temporal y estrategia de alineamiento. SDI y sincronización físicos requieren hardware y validación.
- Enlazar telemetría con IDs de ruta, no asumir latencia extremo a extremo desde un buffer de navegador.

## Dimensionamiento de ejemplo
MAIN 15 Mbps + BUP 15 Mbps implica 30 Mbps nominales salientes antes de audio, encapsulado, cifrado, retransmisiones y margen. Dos retornos de 4 Mbps son 8 Mbps nominales entrantes. Cada cámara auxiliar suma capacidad. El consumo agregado de bonding depende de su política de redundancia. Medir capacidad sostenida, CPU/GPU y jitter bajo carga, no sólo un test de velocidad. Perfiles y cantidad reales se pactan con producción.

## Hitos de implementación y aceptación
1. Orquestador multi-evento/multi-ruta, registros y estados independientes; preservar la variante web de una señal que ya fue usada en PC/Android por WireGuard.
2. Banco de cuatro rutas simultáneas MAIN/BUP/RETURN/INTERCOM, dos nodos lógicos de Core, fuente sintética distinguible por ruta. Validar aislamiento, autenticación, bitrate/fps reales, audio/video, métricas por ruta, reconexión y que detener una ruta no interrumpa las demás.
3. Dos receptores Core en máquinas separadas, pruebas de caída de un nodo y una ruta; continuidad verificada por recuento/hash o marcas temporales e informe de cortes, no inferida.
4. Validación física Edge ↔ canal, Starlink + 4G/5G, SDI, retornos simultáneos, audio IFB/intercom (mix-minus), turnos de larga duración. Aplicar cambios de compresión sin corte solo tras validarlo.
5. Panel de múltiples partidos, inventario y asignación de capacidad, permisos, métricas independientes y configuración de redundancia. Todo local/open source donde sea viable, sin contratar servicios.

Estado al 2026-12-31: prueba web PC/Android por VPN confirmada por usuario; 1080p29.97 y 1080p60 extremos validados en laboratorio con dos clientes HTTP. SRTLA probado en laboratorio separado; no hay prueba de un partido real con múltiples rutas ni SDI físico.