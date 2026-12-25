# Fredo ST: SRTLA resilience laboratory

Verified on 2026-12-25 via [GitHub Actions run 51807558816](https://github.com/cerganico-dot/fredo-st/actions/runs/51807558816) (artifact 17857201077). The report is also archived in [machine-readable JSON](evidence/2026-12-25-srtla-resilience.json).

## Results

| Scenario | Media datagrams intentionally discarded | Received frames | Frame hashes identical to the source | Max receiver progress gap |
| --- | ---: | ---: | --- | ---: |
| Healthy dual-path control | 0 | 350/350 | yes | 0.319 s |
| Deterministic near-5% data loss (one every twenty offered data datagrams per phase and path) | 73 | 350/350 | yes | 0.319 s |
| Five-second complete path outage | 201 (plus one queued datagram discarded) | 350/350 | yes | 0.319 s |

All three used actual SRTLA send/receive binaries and established two distinct sender connections. The blackout selected the more-used of the two routes: the other path forwarded 426 media datagrams during the outage; after restoration, the affected path again forwarded 12. Counts include retransmitted packets and are not unique frame counts. Frame hashes compare complete ordered decoded content, not merely bytes arriving. The progress gap is between FFmpeg output progress updates, not glass-to-glass latency.

## Reproduce locally (Linux)

Install FFmpeg with libsrt and libx264, iproute2, Python 3, compiler, make, Git and util-linux. Clone [BELABOX/srtla](https://github.com/BELABOX/srtla) into a separate directory and detach at reviewed commit `37862da3d0c13b46956efd3f88877053293d97d6`, then run `make` there. The upstream repository is AGPL-3.0; its source is not vendored by Fredo.

Run from the Fredo repository root (set `SRTLA_DIR` to the absolute build directory):

```sh
sudo unshare --net bash -c 'set -e; ip link set lo up; exec python3 "$1" --srtla-dir "$2" --output "$3"' _ "$PWD/lab/srtla_resilience.py" "$SRTLA_DIR" "$PWD/srtla-resilience-summary.json"
```

The script refuses to run if there is any interface other than loopback. It uses a synthetic silent test pattern and one-time randomly generated SRT passphrases, strict encryption, 3000 ms SRT latency, 40-packet reorder tolerance, and two UDP paths with 25/35 ms fixed one-way delay. No production credentials, media, or raw logs are saved. CI runs only on relevant changes or explicit dispatch, not a new scheduled task.

## What this does not yet show

The proxy injects impairments into two real UDP paths on one isolated runner. This is **not** a physical Starlink plus 5G test, a distributed Internet test, a proof of bitrate aggregation under capacity constraints, a glass-to-glass latency measurement, or a production security certification. No private signals are exposed.

The upstream BELABOX README explicitly identifies its open-source receiver as unsupported for production. It is a reproducible lab dependency here; investigate a maintained open receiver or an audited fork before real deployments. Next gates are independent endpoint trials with bandwidth and jitter limits, measurement of failover and adaptive bitrate through real modem paths, packet confidentiality and per-device authorization, then intercom/IFB and SDI.
