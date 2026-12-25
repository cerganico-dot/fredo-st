# Fredo ST: HD protected audiovisual continuity gate

**PASS** 25 Dec 2026 [GitHub Actions run 51829189260](https://github.com/cerganico-dot/fredo-st/actions/runs/51829189260), job 160233796229, artifact 17864289745. [Sanitized permanent evidence](evidence/2026-12-25-srtla-hd-message-gate.json). Tested commit 00d1eb1.

## What changed

[Original SRT FILE/Stream HD gate](https://github.com/cerganico-dot/fredo-st/actions/runs/51828606986) failed: first chunk reached durable journal after first fixed playout deadline and no positive chunk ACK; 50 chunks / ~52.1 MB pending, no invented output. The protected SD 320x180 test passed, but that implementation could not be qualified at HD.

This version uses encrypted SRT Live Message mode over actual pinned BELABOX SRTLA. It distinguishes transport mode from protected application delivery: TLPKTDROP and timestamp-based transport playback are disabled; the receiver's fixed clock is responsible for release. Each SRT message includes a per-direction consecutive 32-bit sequence and up to 1312 payload bytes (1316 total). Missing/out-of-order messages reject the session, and the bounded concurrent sender retries unacknowledged chunks. Full media-chunk SHA-256 and sequence/PTS validation, durable receiver ACK and sender disk spool remain unchanged. Configuration: NAK reporting, reorder tolerance 64 packets, SRT max bandwidth 20 MiB/s, 12-second bounded send/receive, 4-second peer idle, no close linger. A receiver intentionally loses one ACK after commit to exercise replay. This does not mean SRT Live mode by itself provides perfect real-time continuity.

## Results at 1080p50

- 65 s H.264 video, 1920x1080 at 50 fps, 48 kHz mono AAC synthetic marker pulses; continuous MPEG-TS mean 1,040,545 B/s (~8.324 Mb/s). No protected media.
- Complete disconnection of both emulated paths for 19 seconds (t=12–31), fixed delayed release 50 seconds.
- 3,250/3,250 video frames, 3,048/3,048 decoded audio frame hashes/PTS, 3,121,152 PCM samples, encoded bytes and PCM SHA-256: exact.
- 63 interior A/V pulse/flash marker pairs, maximum measured offset 1.333 ms for both source and receiver. 1.333 ms is a marker estimate, not SDI/genlock precision.
- 65 durable chunks acknowledged; 1 deliberately lost ACK, 1 idempotent duplicate, zero pending at finish.
- 2,872 SRT media datagrams dropped during cutoff. 50,631 and 4,529 media datagrams forwarded via the two emulated paths; observed 65 reverse application packets.
- First new durable receiver arrival 1.322 s after network return; all chunks captured during cutoff delivered in 6.492 s. Pending peak 21 chunks / 21,765,700 B. Minimum scheduled playout margin 28.678 s, max release lateness 0.033 s; no alarm.
- Negative control, same planned blackout and only 10 s delay: 11 chunks delivered before explicit PLAYOUT_GAP at seq 11 during blackout. No synthetic freeze frames or silent success.

This is a short actual transport pass over emulated local paths, not a physical Starlink/5G/WAN or broadcast output qualification. The source is pre-encoded then released at true capture cadence. A/V is checked after real decode. Hardware SDI, clocks, simultaneous actual independent networks, bitrate adaptation, FEC, authenticated device identities and production receiver qualification remain separate. This result justifies attempting a 30-minute soak with repeated outages and sustained losses; that longer test must generate its own evidence. No guarantee across arbitrary outage duration, insufficient capacity, power loss or storage exhaustion.

[Original SD integration](https://github.com/cerganico-dot/fredo-st/blob/lab/srtla-av-continuity-20261225/lab/SRTLA-AV-CONTINUITY.md) • [Protected TCP design and two modes](LOSSLESS-DELAYED.md) • [Old failed HD result](evidence/2026-12-25-srtla-hd-gate.json).
