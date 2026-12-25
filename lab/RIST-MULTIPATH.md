# Fredo ST / Native RIST multi-link alternative

**Verified 2026-12-25**: [3 s recovery buffer / 1 s link timeout CI run 51818160800](https://github.com/cerganico-dot/fredo-st/actions/runs/51818160800) passed with both native modes. [Full passing JSON](evidence/2026-12-25-rist-multipath-buffer3000.json). [Earlier 1.5 s buffer / 1.5 s timeout CI run 51817771525](https://github.com/cerganico-dot/fredo-st/actions/runs/51817771525) failed integration and is retained [as evidence](evidence/2026-12-25-rist-multipath-buffer1500.json).

## Real transport and results

Installed Ubuntu 24.04 librist4 and rist-tools 0.2.10+dfsg-2; both CLI tools are real distro-packaged binaries, no SRTLA helper. One sender and one receiver process per mode, two UDP paths, RIST Main Profile with ephemeral AES-256 configured on both endpoints. Synthetic silent 640x360 H.264, 25 fps, 75 seconds, MPEG-TS CBR 1.8 Mbps paced in real time. Two network routes emulated in isolated loopback-only namespace with distinct UDP ports, one-way delay 25/45 ms + up to 6 ms jitter, independent seeded 5% loss of large outgoing datagrams, total alternating one-path outages 20–30 s and 48–58 s.

No commercial stream, device or WAN used. The measured UDP payload bandwidth excludes IP/UDP headers; comparisons are within one scenario, not directly comparable to HD SRTLA runs.

| Passing configuration (3000 ms buffer, 1000 ms peer timeout) | Duplicate (weight=0) | Weighted (weight=1) |
|---|---:|---:|
| Exact source TS bytes | 16,873,752 / 16,873,752 | 16,873,752 / 16,873,752 |
| Exact decoded frame hashes | 1,875 / 1,875 | 1,875 / 1,875 |
| Received source datagrams | 12,822 / 12,822 | 12,822 / 12,822 |
| Normal-period combined outbound wire-payload / source-payload | 2.065x | 1.0968x |
| Mean combined offered wire-payload (entire run) | 3.303 Mbps | 2.002 Mbps |
| Native receive flow cumulative recovered / lost (last stats report) | 183 / 0 | 860 / 0 |
| Native sender retransmitted (sum of peer instantaneous interval counts) | 198 | 908 |
| Native receiver duplicate observations (sum of instantaneous counts) | 8,432 | 29 |
| Median UDP input→output unique datagram delay | 3.0313 s | 3.0314 s |
| P95 UDP input→output delay | 3.0507 s | 3.0500 s |
| Max output UDP datagram gap | 0.0274 s | 0.0215 s |
| First restored-route large outgoing datagram (cut 1 / cut 2) | 0.1448 / 0.1572 s | 0.1496 / 0.1583 s |

No sender or receiver restart during these single-route outages. Independent payload comparison establishes exact transport, not just partial decode; native-flow statistics exclude a small report-tail difference (12,821 received reported vs 12,822 captured UDP output), so no claim of exact retransmit count beyond native observed interval reports. The stats extractor records scope path, last, maximum, and sum; cumulative values use only the last report. Input→output delay is a UDP-level measurement, **not glass-to-glass latency**. "Large datagram" means a wire-size class (>=1000 bytes) and is not blindly labeled retransmission. 

The earlier 1.5 s buffer configuration had 12,821 / 12,822 and 12,728 / 12,822 output datagrams; strict decode failed in both modes. After changing two knobs (buffer to 3 s and peer timeout to 1 s), both passed the same faults. A single run is not a statistically robust proof that either knob alone caused the improvement.

## Alternatives and design choice

| Approach | Functionality | Bandwidth / limitation | Best use |
|---|---|---|---|
| Native RIST duplicate | One protocol-level receive flow merges copies from independent paths; ARQ for residual loss | ~2× normal bandwidth, each surviving link must support full stream and repair headroom | Critical live links with two genuinely independent full-rate ISP paths |
| Native RIST weighted | Stripes media according to link weights; receiver reorder, ARQ and link timeout | Here ~1.10× normal bandwidth, retransmitted more often. Without enough surviving capacity, no way to keep source rate; reduce bitrate | Both links constrained or economical contribution; preserve buffer |
| Native SRT group broadcast | SRT v1.5 socket groups replicate across member connections | ~2×; build option ENABLE_BONDING=ON (off by default), reconnect member sockets from application | Alternative redundancy transport; **not exercised in this trial** |
| Native SRT main/backup | Active path + prepared standby | Avoids duplication most of time; needs failover timing, not summed capacity | Backup LTE/5G, full-rate capacity on both |
| Native SRT FEC | XOR parity packet protection, plus optional ARQ | Parity overhead/latency, finite recovery window; cannot replace independent path capacity. **Not exercised here** | Random/burst loss on a path where RTT makes repair late |
| Existing SRTLA | UDP multi-path routing under SRT; real tests retained | Community receiver specifically unsupported for production by upstream | Current lab baseline pending WAN and maintained implementation |

The RIST trial demonstrates an integrated, distro-deployable alternative to the unsupported SRTLA receiver. It does **not** establish superiority to SRTLA under a common realistic WAN/HD test, nor that package version 0.2.10 is the right production version. For Fredo ST prioritizing continuity, I would use duplicate where both WANs can carry the stream; offer weighted as an operator-selected profile with adaptive bitrate/actual link capacity checks. Require maintained/pinned libRIST release, independent real WAN trials, per-device authentication plus secure key distribution, and regression tests for total outages, keyframe resync and decoder continuity. The single-route test cannot prove recovery from simultaneous outage; RIST still has finite buffer; a longer complete disconnect requires gap signaling and application session supervision. 

### Primary references

- [RIST Forum: multi-link operation (replication vs load sharing)](https://www.rist.tv/articles-and-deep-dives/2022/5/9/multi-link-operation-using-rist)
- [RIST Forum: SMPTE ST 2022-7 switching and one shared buffer](https://www.rist.tv/articles-and-deep-dives/2024/5/7/enhancing-network-reliability-smpte-st-2022-7-hitless-switching-explained)
- [Ubuntu ristsender CLI](https://manpages.ubuntu.com/manpages/noble/man1/ristsender.1.html) and [ristreceiver CLI](https://manpages.ubuntu.com/manpages/noble/man1/ristreceiver.1.html)
- [libRIST source: native statistics fields](https://sources.debian.org/src/librist/0.2.11%2Bdfsg-1/src/stats.c/)
- [Haivision SRT native group quick start](https://github.com/Haivision/srt/blob/master/docs/features/bonding-quick-start.md)
- [Haivision SRT FEC parameters and limits](https://github.com/Haivision/srt/blob/master/docs/features/packet-filtering-and-fec.md)

### Reproduce

Install Ubuntu 24.04 rist-tools, ffmpeg, iproute2, util-linux. From repo root:

```sh
sudo unshare --net bash -c 'set -e; ip link set lo up; exec python3 "$1" --output "$2"' _ "$PWD/lab/rist_multipath.py" "$PWD/rist-multipath-summary.json"
```

Only JSON aggregate counters retained. This is a lab branch; no releases, scheduling, production infrastructure, or users' streams touched.
