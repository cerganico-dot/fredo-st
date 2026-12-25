# Fredo ST prolonged resilience and reconnect laboratory

**Verified PASS, 2026-12-25 13:21 ART.** [GitHub Actions run 51813152867](https://github.com/cerganico-dot/fredo-st/actions/runs/51813152867), job 160182607574, artifact 17859815560. [Permanent sanitized data](evidence/2026-12-25-srtla-long-reconnect.json).

The lab runs the same pinned real SRTLA binaries as the preceding resilience experiment, with two encrypted SRT paths in a dedicated loopback-only network namespace. Source: 320x180, 25 fps, H.264 synthetic silent test video, streamed in real time. No actual signals or credentials. Buffer latency 3000 ms. This is not yet a test of two remote endpoints or actual Starlink/5G.

## Sustained loss and intermittent failure: 4 minutes

- 240 seconds / 6,000 frames received, all 6,000 decoded hashes match the source exactly. Session elapsed 243.248 seconds, maximum gap between receiver progress updates 0.319 seconds (not end-to-end latency); no process restart.
- Deterministic 5% loss plus a burst of 3 data datagrams every 500 per route, 25/35 ms fixed one-way delay plus up to 6 ms deterministic jitter, and four alternating complete 8-second route cuts (all UDP traffic both directions). Total observed drop fraction was 2,677 of 23,584 offered data datagrams (11.35%, including full path cuts and repeated transmissions, not unique packet loss).
- SRT's actual R retransmission flag was present on 4,252 offered datagrams; 3,334 were forwarded, 918 discarded by the fault injector. 3,312 NAK control packet observations. Of 1,792 distinct dropped sequence/socket identifiers, 1,759 subsequently had a retransmission-marked packet reach the upstream UDP socket (98.16%). Drop to first R-marked retransmission forwarded: median 149 ms; P95 298 ms; maximum 853 ms. The latter is a relay observation, not an ACK or playout confirmation. Some datagrams not matched in this metric may be duplicate/repeated or delivered beyond the measurement boundary; frame hash identity is the independent decoded-media result.

| Cut | Emulated connection | Surviving connection's forwarded data datagrams | First media on restored route |
|---|---|---:|---:|
| 28.8–36.8 s | Path 1 | 701 | 0.209 s |
| 79.2–87.2 s | Path 2 | 665 | 0.138 s |
| 129.6–137.6 s | Path 1 | 679 | 0.086 s |
| 180–188 s | Path 2 | 693 | 0.098 s |

**Within-session recovery** means an individual route can return and carry media without restarting the encoder and receiver; retransmissions repair lost packets that remain within playout time. We did not measure glass-to-glass delay.

## Total outage: automatic new session, not uninterrupted transmission

Both routes cut at t=13s and restored at t=32s (19-second full blackout, longer than the 3s SRT buffer).

| Attempt | Result |
|---|---|
| Initial session | Receiver exited; 337/1,000 frames decoded, not continuous. |
| First retry after 1s | Registration timed out; restored network not yet usable by the attempted SRTLA group. |
| Second retry after 2s | Fresh encrypted session: 450/450 new frames, exact hashes; both routes registered. |

A bounded supervisor detects process exit, missing registration, or 7-second receiver progress stall; closes stale processes; starts a fresh loopback session/ports/ephemeral key with backoffs 1,2,4 seconds (up to 3 retries). In this trial, route traffic resumed 5.968/5.978s after restoration; first receiver output progress 13.638s after restoration (includes startup, input probing and buffering). The supervisor restarted the synthetic file from the beginning to get a deterministic independent control. It did not recover video captured during the connection loss and is not a deployed service or a real live-encoder continuity mechanism.

SRT retransmission is time-bounded. The official SRT [packet header definition](https://github.com/Haivision/srt/blob/master/srtcore/packet.h) specifies R bit 26 in the second header word; [socket options](https://github.com/Haivision/srt/blob/master/docs/API/API-socket-options.md) and [protocol draft](https://github.com/Haivision/srt-rfc/blob/main/draft-sharabayko-srt.md) explain too-late packet drop and retransmission. An outage exceeding the latency buffer cannot be assumed recoverable without additional delay or an independent recording/spool. For live broadcast, the reconnected receiver should resync to fresh IDR/keyframe and signal gap; if zero data loss is needed for recorded contribution, maintain a separately authorized local recording/spool with store-and-forward and label it delayed, not instantaneous live. That is not implemented in this trial.

## Reproduce

Build the pinned SRTLA commit as in [the previous lab README](README.md). From the repository root set SRTLA_DIR to the absolute build directory:

```sh
sudo unshare --net bash -c 'set -e; ip link set lo up; exec python3 "$1" --srtla-dir "$2" --output "$3"' _ "$PWD/lab/srtla_soak.py" "$SRTLA_DIR" "$PWD/srtla-soak-summary.json"
```

Supported --soak-seconds 180–300; default 240. CI has 12 minute cap, manual or changed-path runs only. No raw video, keys, packet payloads, IP addresses beyond synthetic loopback, or raw logs are archived. Previous 16/16 security and 3/3 resilience checks remain untouched in their branches.

## Next engineering gates

- Longer 30–60 min trials with HD/realistic bitrates and measured capacity oversubscription, jitter, RTT and latency/buffer sensitivity.
- Backoff optimization and explicit keyframe rejoin/continuity reporting, with sustained hard disconnects of either endpoint.
- WAN trials in separate authorized endpoints using real Starlink and 5G, and a per-device authenticated control plane. The upstream community SRTLA receiver is a laboratory dependency only, not a production-supported receiver.
