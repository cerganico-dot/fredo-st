# Fredo ST: RIST HD30 qualification (started, not passed yet)

The two native libRIST modes that passed the short 3-second-buffer trial are now scheduled in independent GitHub-hosted public Ubuntu 24.04 jobs. The weighted and duplicate modes each have one 1080p25 4 Mbps H.264 CBR test of **1800 seconds of real-time media**, not just offline simulation. Separate runners avoid CPU/relay contention and fail-fast is disabled so a failed candidate does not cancel the other. No new scheduled automation, paid infrastructure, production signals, WAN, physical ISP, or SDI device used.

## Gates

- Same 3-second recovery buffer and 1-second peer timeout as the verified shorter RIST test. Ephemeral AES-256 Main Profile. Source generated at test start, silent 1920x1080 25 fps, 4 Mbps CBR H.264 (TS mux 4.3 Mbps) with GOP 25 and no B-frames.
- Twelve alternating full single-route outages (all UDP bidirectional traffic, 8 or 12 seconds each) on the same schedule as SRTLA HD30: at 8%, 15%, 22%, 29%, 36%, 43%, 50%, 57%, 64%, 71%, 78%, 85% of the run. Independent seeded 5% large outgoing datagram loss plus bursts of 3 every 500 per route. Fixed one-way delays 25/35 ms plus 0–6 ms jitter, isolated loopback-only network namespace.
- Pass requires 45,000 strict-decoded frame hashes, relative PTS and durations identical to the source, exact complete source→received TS byte hashes, all input datagrams sent, both RIST processes still alive at finish, no capture/relay errors, and all 12 outages exercised, surviving path used and restored path data observed. Each failed candidate is preserved as failure, not silently discarded.
- Source and received MPEG-TS are streamed through files, not retained in RAM. Native JSON sender and receiver stats collect ARQ, recovered/lost, instantaneous retransmission observations, bandwidth, RTT; last cumulative flow stats are the cumulative evidence, not sums of repeated cumulative readings.
- UDP-level matched packet latency uses hash uniqueness and one in every 17 source datagrams as sample; no capture contents or ephemeral passwords copied to the report. Wire payload bitrate excludes IP/UDP overhead; no glass-to-glass claim.

The result is not yet qualification. A 30-minute media stream plus source encode and decode take time. A job has a conservative 100-minute cap. At completion, verify each job's test outcome and both sanitized artifacts, preserving exact numbers and any failing cut/byte/hash comparison. If no report is produced, diagnose the precise failed step before any rerun.

## Reproduce one mode

Ubuntu 24.04 distro rist-tools + FFmpeg:

```sh
sudo unshare --net bash -c 'set -e; ip link set lo up; exec python3 "$1" --mode "$2" --output "$3"' _ "$PWD/lab/rist_hd30.py" weighted "$PWD/rist-hd30-weighted-summary.json"
```

Use `duplicate` as the other mode. Do not run both HD tests in the same constrained runner.

Prior verified 75-second results and the initial failed configuration remain in [RIST-MULTIPATH.md](RIST-MULTIPATH.md). Existing SRTLA HD30 experiments and protected broadcaster experiments are untouched.
