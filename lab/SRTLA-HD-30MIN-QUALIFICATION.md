# Fredo ST — 30-minute HD endurance qualification: PASS (25 December 2026)

**All predeclared laboratory gates passed.** Run [51830014221](https://github.com/cerganico-dot/fredo-st/actions/runs/51830014221), job 160236417192, artifact 17867208928, source commit ed75a0a. [Full sanitized JSON](evidence/2026-12-25-srtla-av-hd30.json).

## Verified positive trial

- 1800 seconds at 1080p50 H.264 + AAC; 50-second protected delay. Actual mean TS source 8.275 Mb/s; configured catch-up cap five times that (41.375 Mb/s), not a claim of measured ISP capacity.
- All 90,000 decoded frames, 84,376 audio packets/frames, 86,401,024 PCM samples, complete TS bytes, frame hashes and timestamps exactly match source. All 1,800 durable chunks ACKed and released, zero remaining and zero alarms.
- A lost ACK caused one idempotent duplicate. Peak 22 pending segments / 22,696,300 bytes. Minimum release margin 27.6 s (required >=5 s) and maximum release lateness 0.082 s.
- Five complete 19-second link outages and five alternate 8-second single-route cuts; sustained seeded loss plus burst/jitter. Both routes forwarded media. Across protocol sessions 2,210,533 offered data datagrams (including repeat offers) and 157,030 discarded; 719,753 forwarded retransmission-flagged datagrams. Session identities can reset so distinct sequence counts must not be conflated across sessions. One connection-refused during recovery was recovered by reopening; no incomplete media.
- All five total outage backlogs recovered within 5.488–6.651 seconds of link restoration, and arrival lag returned to <=2.5 s in 6.396–8.024 s. Single-route cut chunks recovered within 0.418–0.575 s. First media arrival after first restoration 1.534 seconds.
- 1,798 paired interior pulse/video markers; worst absolute marker offset 1.333 ms in both source and receiver, no added A/V drift.
- Negative control 10-second delay correctly raised PLAYOUT_GAP seq=11; no fabricated frames.

| Fault | Last cut chunk received after restoration | Return to arrival lag <=2.5s |
|---|---:|---:|
| both_paths_down | 6.651 s | 8.024 s |
| both_paths_down_2 | 5.488 s | 6.396 s |
| both_paths_down_3 | 5.620 s | 6.462 s |
| both_paths_down_4 | 5.857 s | 6.914 s |
| both_paths_down_5 | 5.497 s | 6.426 s |
| single_cut_1 | 0.465 s | 1.422 s |
| single_cut_2 | 0.444 s | 1.405 s |
| single_cut_3 | 0.466 s | 1.471 s |
| single_cut_4 | 0.418 s | 1.395 s |
| single_cut_5 | 0.575 s | 1.371 s |

**Scope:** synthetic source and emulated loopback routes using actual encrypted SRTLA/ACK transport, not a physical camera, SDI, independent ISPs, live low-latency playout or guarantee. Separate 20-second public WAN test proved SRTLA connectivity over an authenticated tunnel, not the integrated HD30 WAN qualification.

## Original declared protocol

## Declared admission conditions before run

- 1,800 seconds of 1920x1080 at 50 fps H.264, 8 Mb/s nominal video + 48 kHz AAC mono synthetic pulse markers. No private or copyrighted material. 90,000 video frame target, all audio packets/decoded PCM and marker synchronization measured.
- Actual pinned SRTLA sender/receiver over two emulated independent loopback routes. SRT encrypted message API, no transport late drop, per-message sequence validation, ordered SHA-256 chunks and durable receiver ACKs, bounded in-flight pipeline of 12 and restart/replay of unacknowledged media.
- Source generated then released over 1,800 seconds at real media cadence. Receiver fixed protected delay 50 seconds. All original TS bytes emitted at scheduled chunk boundaries to FFmpeg decoder; verify ordered frame hashes and timestamps, decoded PCM SHA and marker offsets identical to source.
- Five total blackouts of 19 seconds starting at t=12, 300, 650, 1050, 1450 s. Five alternating one-route blackouts of 8 seconds starting at t=120, 475, 850, 1250, 1680s. Deterministic sustained 5% packet loss plus 3-packet burst every 500 and bounded jitter, 25/35 ms path delays, in positive case. Deliberate ACK loss after durable commit. Negative control same planned initial blackout and insufficient 10-second delay; must raise a gap rather than synthesize media.
- Strict additional long-run gates: minimum observed playout margin >=5 seconds, actual dropped data in every full outage and return to receiver arrival lag <=2.5 s after each, before the next fault. Exact frame/PTS/audio/encoded-byte comparisons, 1,800 ACKs, no pending chunks or alarms. Report actual fault-by-fault metrics; failure is explicit.
- Free public CI, 65-minute wall cap, no recurring task. Initial 9 GiB temporary disk requirement and second source-size-based capacity preflight. Visual/audio marker decoding streamed in small records; memory bounded relative to media (packet/hash metadata retained). Receiver temporary disk journal retains bounded source size for exact verification. No raw media archived.

The original acceptance criteria were applied after completion. This is still an emulated two-route transport laboratory, not an SDI/WAN/camera/Starlink/5G physical qualification or guarantee. In case of early failure, distinguish setup/preflight from on-air deadline. Production work still includes actual capture and output clocks, authenticated device identities, physical-WAN capacity/latency, disk power-loss and retirement, ABR/FEC, monitoring and backup playout.
