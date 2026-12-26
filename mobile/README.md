# Fredo ST — Samsung camera test, LAN (Windows receiver)

This first test uses Larix Broadcaster as a temporary camera source and FFmpeg on a Windows PC. No subscription, cloud receiver or public port forwarding needed. This is **not** a bonding test yet.

1. Install [Larix Broadcaster for Android](https://softvelum.com/larix/android/) from the official link. Connect phone and PC to the same private Wi-Fi/LAN (no guest isolation).
2. Verify `ffmpeg -version` in PowerShell. Download and inspect Receive-FredoST.ps1. From its folder run `powershell.exe -NoProfile -File .\Receive-FredoST.ps1`. If Windows blocks a downloaded script, inspect it first, then use `Unblock-File -Path .\Receive-FredoST.ps1` on that file only; do not alter system execution policy.
3. Choose the PC's LAN address. The receiver generates an ephemeral passphrase. Keep it private; do not transmit it to support/chat. If Windows prompts, allow FFmpeg on Private networks only.
4. In Larix add a connection named Fredo ST: URL shown in console, SRT Caller, latency 1200 ms, AES-256 (32 bytes), passphrase shown in console. Set video to H.264 720p30 2 Mbps, AAC audio. Start broadcast.
5. Preview on PC (optional) in a separate PowerShell: `mpv --force-window=yes --demuxer-lavf-format=mpegts udp://127.0.0.1:12345`. The receiver saves capture.ts and a redacted receiver.log locally. Stop phone first, then receiver if still running. Don't share recordings unless authorized.
6. Test clear image and audio first for 1–2 minutes. Then make a 25-minute run; Larix free streaming time limit is 30 minutes before watermark (see vendor). Verify saved recording with ffprobe and inspect decoder errors. Camera input requires an independent timestamp/frame counter to prove exact loss; recording frame count alone is insufficient.

Scope: local FFmpeg SRT AES-256 + tee recording pipeline tested with synthetic H.264/AAC (100 video frames, 188 audio frames, exit 0). Windows script, MPV preview and actual phone camera pending end-to-end test. No firewall changes are made by the script, and nothing is uploaded.
