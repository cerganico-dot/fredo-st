# Fredo ST Windows LAN receiver quality check — LAB
The operator reported working Larix → SRT → Windows FFmpeg/FFplay video and audio, approximately one second at the 200 ms SRT setting. This is an operator observation, not instrumented latency or verified zero-loss transport. This local-only script audits a **recorded receive-side file**, not the FFplay screen.

## Run after a capture
Place Audit-FredoCapture.ps1 in a local folder. FFmpeg and FFprobe must be available on PATH. In PowerShell, from that folder:
```powershell
.\Audit-FredoCapture.ps1 -CapturePath "C:\path\receive.ts"
```
The script reads the file and saves a new JSON next to it, named receive.ts.fredo-qc.json; no upload, network, key or source-file modification. If a report exists, choose a new path using -ReportPath. Use -AllowNoAudio only for deliberately silent video.

Optional exact decoded comparison, where a technically comparable source recording is available:
```powershell
.\Audit-FredoCapture.ps1 -CapturePath "C:\path\receive.ts" -ReferencePath "C:\path\source.ts" -ReportPath "C:\path\comparison.json"
```
The comparison checks decoded frame sequence hashes at yuv420p, dimensions and normalized decoded PCM s16le hash and sample metadata. It does not certify equality of differently encoded camera views, packet loss before recording, or all transport timing. It is a useful exactness gate for identical-codec passthrough test material.

## Meaning of results
- PASS_RECEIVER_QC_ONLY: decoded video/audio, valid nominal cadence and no detected gaps or decoder errors in recorded material. **Not end-to-end proof.**
- PASS_REFERENCE_DECODED_COMPARISON: both captures pass receiver QC and have matching decoded frame sequence and audio PCM. Only valid for the comparable reference, not universal zero-loss.
- CHECK_FAILED_OR_INCONCLUSIVE / REFERENCE_MISMATCH_OR_INCONCLUSIVE: investigate; never reconstruct missing frames or declare success.
- FFplay fd counter is presentation drop count, not loss at the transport or file. Disabling frame drops cannot prove no source frame loss.
- VFR, intentional cadence changes and edit gaps can be flagged. Estimated missing slots describe nominal cadence only.

## Next controlled physical trial
Use a short owned or synthetic numbered reference, same output bitrate/frame rate, and separate receive recording. First 200 ms LAN setting and then 400 ms (same source/network); document source/receiver frame count, errors, A/V continuity and measured visible clock delay. If live camera source is not recorded, only receive QC and visual latency can be established. Do not compare a transcoded live image hash to a pristine file. No private IP, password, or production stream in shared evidence.
Keep LAN low-latency mode separate from 50 s protected WAN bonding; two physical ISPs, SDI, 1080p50 camera and live talkback remain separate qualification gates.
