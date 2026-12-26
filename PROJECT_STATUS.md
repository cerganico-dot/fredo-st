# Estado coordinado — Fredo ST
Actualizado 26/12/2026, 20:38 ART.

## Evidencia
- [Seguridad transporte](https://github.com/cerganico-dot/fredo-st/actions/runs/51687374711) 16/16, intentos no autorizados cero bytes.
- [SRTLA HD30 baja latencia](https://github.com/cerganico-dot/fredo-st/blob/lab/srtla-broadcast-hd30-20261225/lab/HD30.md) 1080p25, 45.000/45.000 cuadros, 12 cortes alternados, ARQ mediana 117 ms. Corte total no permite restitución instantánea.
- [RIST HD30](https://github.com/cerganico-dot/fredo-st/blob/lab/rist-hd30-20261225/lab/RIST-HD30.md) weighted/duplicate fallaron (44.975/45.000). No aprobados.
- [Intercom/IFB](https://github.com/cerganico-dot/fredo-st/actions/runs/51812665103) 36/36 pruebas aisladas, sin WAN.
- [HD30 protegido SRTLA + A/V](https://github.com/cerganico-dot/fredo-st/blob/lab/srtla-av-hd-30min-20261225/lab/SRTLA-HD-30MIN-QUALIFICATION.md) 90.000/90.000 cuadros 1080p50, audio exacto, D50, cinco cortes totales 19 s, cinco individuales, rutas emuladas.
- [WAN HD65 protegido](https://github.com/cerganico-dot/fredo-st/blob/lab/srtla-av-wan-20261225/lab/PROTECTED-WAN.md) 3.250/3.250 cuadros/PCM exactos, corte de 19 s, recuperación pendiente 7,692 s, 10/10 gates; dos servidores internet autenticados, dos rutas lógicas sobre mismo túnel.
- [Capacidad limitada](https://github.com/cerganico-dot/fredo-st/blob/lab/srtla-av-capacity-20261225/lab/SRTLA-HD-CAPACITY.md) 4.000/4.000 cuadros A/V 1080p50, 16,63 Mbps capacidad y D35; alarmas por capacidad y almacenamiento insuficientes.
- [WAN HD30 protegido](https://github.com/cerganico-dot/fredo-st/blob/lab/srtla-av-wan-hd30-20261225/lab/PROTECTED-WAN-HD30.md) APROBADO 10/10 gates y 10 ventanas de fallos, 90.000/90.000 cuadros, 86.401.024 PCM exactos, D50, 1800 ACKs, margen corregido 27,743 s. Dos VMs reales, túnel autenticado con rutas lógicas. No repetir ni confundir con dos ISP físicos.
- [CLI de prueba con archivo, sin SDI](https://github.com/cerganico-dot/fredo-st/blob/lab/file-source-operator-20261225/lab/FILE-SOURCE-OPERATOR.md) CI final [51847410408](https://github.com/cerganico-dot/fredo-st/actions/runs/51847410408) 2/2 exacto, 500 cuadros por ejecución, 470 audio frames/packets, 481.280 PCM por canal, 10/10 ACKs, margen mínimo >13 s, lag final <0,61 s. Linux CLI, Windows/WSL no probado.

## Próximos pasos
- Fuente de prueba física: archivo de video local autorizado, no SDI por ahora. Receptor remoto autenticado, rutas Starlink / 4G-5G realmente independientes; comprobar mapeo y capacidad. No afirmar Windows/WSL, SDI físico o hardware certificado antes de probar.
- Separar modo directo de baja latencia y modo protegido con delay. Recuperación depende de buffer, capacidad y almacenamiento. Medir frames/hash/PTS, PCM, sincronismo, ARQ, margen, latencia, alarmas. No ocultar pérdidas.
- Alternativas Go-IRL, IRL SRT Server, Polyemesis y sender Rust son candidatos pendientes, no sustitutos aprobados.
- No duplicar ensayos largos ya aprobados; sin servicios pagos ni automatizaciones ChatGPT nuevas. Leer ramas de evidencia antes de cambios.

## 26/12/2026 — puerta LAN Windows alcanzada (20:38 ART)
Observación del usuario en el chat original: cámara Samsung mediante Larix (SRT caller) → receptor FFmpeg nativo Windows → monitor FFplay. Imagen y audio confirmados por el operador; estimó 1–2 s con SRT 400 ms y ~1 s con 200 ms. Esto es un reporte de usuario de latencia observada, no medición instrumental. Sin SDI, WSL ni mpv. No prueba 1080p50, ausencia de pérdida, WAN o bonding físico. El contador fd de FFplay es descarte del reproductor, no contador de pérdida de transporte; -noframedrop no demuestra integridad. No copiar claves de sesión/IP a documentación pública.
Siguiente puerta: auditar TS recibido (frames decodificados, PTS, errores, audio); una grabación sola no demuestra ausencia de pérdidas extremo a extremo. Después referencia numerada/timecode sintética y comparación emisor/receptor, A/B 200/400 ms mismo bitrate, receptor Windows y monitor. Mantener perfil LAN bajo retardo separado del perfil protegido WAN D50 y de intercom/IFB.

## Windows QC helper — 20:42 ART
[Audit-FredoCapture.ps1](https://github.com/cerganico-dot/fredo-st/blob/lab/windows-lan-qc-20261226/lab/windows/Audit-FredoCapture.ps1) and [operator guide](https://github.com/cerganico-dot/fredo-st/blob/lab/windows-lan-qc-20261226/lab/windows/RECEIVER-QC.md) now test local saved TS, decoded cadence/audio/errors and optional comparable reference. [Windows CI 52026375399](https://github.com/cerganico-dot/fredo-st/actions/runs/52026375399) passed 4 cases, Windows PowerShell 5: clean 125 frames/0 gaps, 241664 audio samples; exact reference matches video/audio; injected gap 124 frames, 1 missing nominal slot detected despite zero decoder errors; mismatch refused with audio exact/video different. Synthetic 5s fixture only, no user's recording and no physical SRT test. Next run audit on saved Windows receive TS; report receiver QC, not end-to-end no-loss. No new task or deployment.
