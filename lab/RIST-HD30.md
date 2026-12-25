# Final result: both RIST HD30 modes FAILED qualification (25 Dec 2026)

Both completed the actual 1800-second transmission, exercised all 12 outages and returned to each restored route without restarts. Neither passed the complete stream gate.

| Measurement | Weighted | Duplicate |
|---|---:|---:|
| Strict-decoded frames / expected | 44,975 / 45,000 | 44,975 / 45,000 |
| Received / sent datagrams | 735,175 / 735,181 | 735,178 / 735,181 |
| Receiver-reported cumulative recovered | 43,532 | 4,711 |
| Sender retransmission observations | 47,012 | 5,042 |
| UDP matched median / P95 latency | 3.0335 / 3.0417 s | 3.0308 / 3.0323 s |
| Aggregate wire payload | 4.71354 Mbps | 8.62335 Mbps |
| Normal aggregate / source ratio | 1.0923x | 2.0578x |
| Restored route data | 0.099–0.180 s | 0.097–0.181 s |
| Exact TS and frame hashes/PTS | FAIL | FAIL |

Both had zero receiver-reported lost packets *within the native flow*, but the byte comparison proved missing source bytes and 25 fewer decoded frames. One missing unique sampled datagram in each trial was timestamped 0 seconds; this suggests a startup handoff issue, not proof that all failures were confined to startup. Native counters cannot override end-to-end qualification. A repeat needs an explicitly verified media-ready handshake/pre-roll and exact full measured-stream integrity; do not forgive missing first frames. Current preferred tested low-latency candidate is SRTLA; total outage continuity remains separate protected delayed mode. These tests were synthetic and loopback-only, not physical WAN or SDI certification.

Evidence: [weighted](evidence/2026-12-25-rist-hd30-weighted.json), [duplicate](evidence/2026-12-25-rist-hd30-duplicate.json), [CI run](https://github.com/cerganico-dot/fredo-st/actions/runs/51818927385).

## Original test protocol

The two native libRIST modes that passed the short 3-second-buffer trial are now scheduled in independent GitHub-hosted public Ubuntu 24.04 jobs. The weighted and duplicate modes each have one 1080p25 4 Mbps H.264 CBR test of **1800 seconds of real-time media**, not just offline simulation. Separate runners avoid CPU/relay contention and fail-fast is disabled so a failed candidate does not cancel the other. No new scheduled automation, paid infrastructure, production signals, WAN, physical ISP, or SDI device used.

## Gates

- Same 3-second recovery buffer and 1-second peer timeout as the verified shorter RIST test. Ephemeral AES-256 Main Profile. Source generated at test start, silent 1920x1080 25 fps, 4 Mbps CBR H.264 (TS mux 4.3 Mbps) with GOP 25 and no B-frames.
- Twelve alternating full single-route outages (all UDP bidirectional traffic, 8 or 12 seconds each) on the same schedule as SRTLA HD30: at 8%, 15%, 22%, 29%, 36%, 43%, 50%, 57%, 64%, 71%, 78%, 85% of the run. Independent seeded 5% large outgoing datagram loss plus bursts of 3 every 500 per route. Fixed one-way delays 25/35 ms plus 0–6 ms jitter, isolated loopback-only network namespace.
- Pass requires 45,000 strict-decoded frame hashes, relative PTS and durations identical to the source, exact complete source→received TS byte hashes, all input datagrams sent, both RIST processes still alive at finish, no capture/relay errors, and all 12 outages exercised, surviving path used and restored path data observed. Each failed candidate is preserved as failure, not silently discarded.
- Source and received MPEG-TS are streamed through files, not retained in RAM. Native JSON sender and receiver stats collect ARQ, recovered/lost, instantaneous retransmission observations, bandwidth, RTT; last cumulative flow stats are the cumulative evidence, not sums of repeated cumulative readings.
- UDP-level matched packet latency uses hash uniqueness and one in every 17 source datagrams as sample; no capture contents or ephemeral passwords copied to the report. Wire payload bitrate excludes IP/UDP overhead; no glass-to-glass claim.

The original test required full qualification. A 30-minute media stream plus source encode and decode take time. A job has a conservative 100-minute cap. At completion, verify each job's test outcome and both sanitized artifacts, preserving exact numbers and any failing cut/byte/hash comparison. If no report is produced, diagnose the precise failed step before any rerun.

## Reproduce one mode

Ubuntu 24.04 distro rist-tools + FFmpeg:

```sh
sudo unshare --net bash -c 'set -e; ip link set lo up; exec python3 "$1" --mode "$2" --output "$3"' _ "$PWD/lab/rist_hd30.py" weighted "$PWD/rist-hd30-weighted-summary.json"
```

Use `duplicate` as the other mode. Do not run both HD tests in the same constrained runner.

Prior verified 75-second results and the initial failed configuration remain in [RIST-MULTIPATH.md](RIST-MULTIPATH.md). Existing SRTLA HD30 experiments and protected broadcaster experiments are untouched.
