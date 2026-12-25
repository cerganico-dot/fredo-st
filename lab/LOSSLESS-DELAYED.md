# Fredo ST: protected delayed contribution laboratory

This independent experiment addresses the complete loss of all transport routes. The prior [4-minute SRTLA experiment](SOAK-RECONNECT.md) recovered single-route outages without frame loss, but after 19 seconds of total outage the receiver had lost part of the original timeline. Reconnection alone is not continuity.

## Two operating modes, not interchangeable

| Mode | Objective | Limits |
|---|---|---|
| Low-latency LIVE | Minimum camera-to-studio delay via multipath bonding, packet retransmission, jitter buffer; alarm if deadline missed. | Cannot transmit data during a complete physical disconnection. The retransmission window is finite. |
| CONTINUITY PROTECTED (delayed) | Retain captured transport chunks on disk, resume exactly at the first unacknowledged chunk, and play on a fixed delayed clock. | Delay, storage and post-outage capacity must cover the fault budget. Cannot guarantee recovery from arbitrary duration outages or loss of the capture/storage device. |

These are separate engineering modes, inspired by the documented [LiveU workflow](https://support.liveu.tv/hc/en-us/articles/58082582940827-Workflow) (live with local storage vs store-and-forward), [LiveU LRT](https://www.liveu.tv/solutions/lrt) (multipath error resilience and adaptive encoding) and [TVU's remote production description](https://www.tvunetworks.com/blog/remote-live-production-checklist/). This is not an implementation of their proprietary protocols or a claim of parity. FEC, adaptive bitrate, route selection, WAN device authentication, SDI/clock/genlock and monitoring remain separate gates.

## Prototype

```
Capture -> Continuous MPEG-TS chunks (1 s, numbered, PTS, SHA-256)
        -> SQLite WAL/FULL sender spool -> transport adapter, retry oldest
                                          |
                                     durable receiver journal
                                          |
                                       exact ACK
                                          |
                               fixed delayed release -> decoder
```

The reference synthetic video is generated without audio, then chunks are released according to a real-time capture clock. The MPEG-TS bytes are split without remultiplexing, preserving PCR/PTS and continuity counters. Chunks are not decoded independently; receiver releases in exact chronological order. Sender deletes only after the receiver transaction commits and a sequence-and-hash ACK is received. Repeated ACK-lost chunks are idempotent; conflicting duplicate, changed PTS, invalid hash and gaps are rejected. A receiver deadline failure raises an explicit PLAYOUT_GAP, never shifts the planned clock or fabricates a frame.

Transport in this step is **TCP to 127.0.0.1, with a controlled connection-rejection interval and a rate cap**; not the production SRTLA adapter, not real WAN, and no network listener outside loopback. The 100-second scenario uses 25 seconds of total blackout, 36 seconds of fixed playout delay, and sender pacing at 4 times source mean byte rate. Receiver feeds a real streaming FFmpeg decoder at scheduled chunk boundaries and compares exact encoded bytes, decoded frame hashes and timestamps against its reference. This is timed release to the decoder, not proof of real SDI playout timing or glass-to-glass latency.

The SQLite prototype uses distinct on-disk journals and reconstructs the sender journal during the outage (not a physical process crash or storage power-loss test). It enforces a logical unread-byte retention cap, not a hard filesystem quota; production needs free-space monitoring, checkpoint/compaction, media session IDs, authenticated integrity, replay protection, receiver retirement and durable playback cursor. The lab uses a temporary directory and does not publish raw media, credentials, or user data.

## Admission criteria and failure semantics

Let `S` be source chunk duration, `O` maximum all-path outage, `R` time to regain service, `B` source bytes/s, `C` useful post-outage byte rate, `J` scheduling and network uncertainty. An engineering starting budget for delayed playout is:

- Delay at least `D >= O + R + S + S*B/C + J`, then verify deadline margin experimentally. Exact deadlines depend on capture phase and transport protocol.
- Durable pending storage at least `B*(O+R+S)` plus overhead and safety margin; never evict unacknowledged media.
- The backlog drains only if `C > B`; approximate drain time `backlog/(C-B)`. Repeated outages require enough average effective capacity.
- Example, not a test: 8 Mb/s video plus overhead (~1 MB/s before overhead), 30-second blackout and 14-second reconnect requires ~44 MB pending before margins. At 4x source rate backlog drains in ~14.7 seconds. The prior 13.6-second receiver rejoin was measured for an independent SRTLA session, not for this TCP prototype. Estimate high bitrate and worst case separately.
- If a cutoff exceeds the configured delay or retention budget, explicitly report a deadline/retention failure. Even if material can be recovered later for recorded delivery, it is not uninterrupted on-air output. A separate backup studio/failover source is needed in that case.

## Reproduce

Linux, Python 3 and FFmpeg (libx264):

```sh
python3 lab/lossless_spool.py --duration 100 --output lossless-summary.json
```

Runs the real-time positive case and a concurrent insufficient-capacity case. Tests wrong ACK retention, reading journal from a reconstructed instance, cap refusal without eviction, idempotent duplicate, conflicting duplicate and sequence gap rejection. Requires approximately 136 seconds plus encoding/setup. Aggregate JSON reports outage/ACK retries, peak queue, first new arrival after restoration, timestamp/hash integrity and smallest observed playout margin. CI publishes only that sanitized verdict.

[GitHub Actions](https://github.com/cerganico-dot/fredo-st/actions/workflows/lossless-delayed.yml) — results pending verification.

Next: wire the chunk protocol over authenticated production transport and actual independent network routes; measure HD 1080p50 with actual SDI, audio synchronization, receiver timing, repeated long outages and 30–60 minute soak; implement adaptive bitrate/FEC independently. No production release yet.
