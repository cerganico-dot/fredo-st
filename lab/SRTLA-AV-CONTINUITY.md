# Fredo ST — protected audiovisual contribution over SRTLA

**Verified PASS 25 Dec 2026, 15:19 ART.** [GitHub Actions 51827856874](https://github.com/cerganico-dot/fredo-st/actions/runs/51827856874), job 160229542708, artifact 17865495121. [Permanent sanitized JSON](evidence/2026-12-25-srtla-protected-av.json). Tested code commit c3e44f3.

This is an integrated laboratory, not two unrelated tests. Actual pinned BELABOX SRTLA sender/receiver binaries (37862da3) carry exact numbered MPEG-TS chunks over encrypted SRT FILE/Stream mode (libsrt 1.5.3, AES-256 passphrase per lab session); two independent emulated UDP return mappings. Receiver must commit full chunk and SHA-256 in its SQLite WAL journal before sending application ACK back through the same SRT connection. Sender deletes only matching ACK; after connection loss it reopens a new SRTLA+SRT group and retries oldest unacknowledged chunks. Bounded pipeline (12 chunks in flight); concurrent ACK reader. This is protected delayed contribution, **not** SRT Live mode or instantaneous broadcast. SRT mode/API semantics: [Haivision socket options](https://github.com/Haivision/srt/blob/master/docs/API/API-socket-options.md). SRT encryption configuration is inherited by accepted socket; this is not per-device identity/authentication or a WAN security audit.

A source generated continuous MPEG-TS from 320x180 25 fps H.264 video with a one-second flash marker and 48 kHz mono AAC tone pulse (synthetic non-musical). Source pre-encoded, then one-second chunks released at real capture cadence without remuxing; each cut at an actual TS video keyframe packet preserves all packet bytes, PCR, PTS and interleaved audio. Receiver released only already-verified chunks to a real FFmpeg decoder on a fixed clock, and never invents or hides a gap. Check full encoded bytes, per-stream decoded hashes/PTS, PCM sample count and hash, audio/video packet counts and decoded pulse/flash alignment.

## Verified results

| Positive scenario | Actual |
|---|---:|
| Source duration / delay | 65 s / fixed 50 s |
| Both-link total blackout | 19 s, t=12–31 |
| Exact received encoded bytes | Yes |
| Decoded video / audio-frame hashes and PTS | 1,625 / 3,048 exact |
| Decoded PCM samples | 3,121,152 exact (SHA-256 also equal) |
| Interior pulse/flash pairs | 63 |
| Maximum pulse/flash offset | 1.333 ms both source and receiver |
| First arrival after network restoration | 6.943 s |
| All chunks captured during cut delivered by | 46.868 s after restoration |
| Smallest fixed playout margin | 2.057 s |
| Largest measured chunk-release lateness | 1 ms |
| Pending peak | 47 chunks / 3,437,204 B |
| Durable chunks and validated ACKs | 65/65, 0 pending at finish |
| ACK deliberately lost after commit / duplicates | 1 / 2, idempotent |
| SRT UDP data forwarded on path 1 / path 2 | 2,190 / 1,496 |
| Reverse application datagrams observed | 66 |
| Outage forward datagrams discarded | 86 |
| Alarm count | 0 |

The matched PCM hash and exact PTS demonstrate no introduced timing offset in this trace; the absolute marker error is derived from 5 ms PCM blocks and video frame PTS, not a precision guarantee. No actual SDI clock or physical audio device. The negative control with same 19 s planned blackout and only 10 s fixed delay released 3 chunks then raised `PLAYOUT_GAP seq=3` at t=13.000 s during blackout, rather than offsetting the clock or inserting frames. It ends there, so it does not attempt long recovery. 

The first real stop-and-wait test [failed the continuity deadline](evidence/2026-12-25-srtla-av-stop-wait.md); the 12-chunk concurrent ACK pipeline fixes that specific test failure. The first CI attempt also required build dependency correction. Do **not** infer a general guarantee or sufficient sustained bandwidth from one finite source that stops at 65 s. The nominal sender pacing cap was 367,583 B/s (5x source mean 73,517 B/s), but actual effective capacity was lower, as seen from the long catch-up and narrow 2.057 s playout margin. HD, 30–60 minute test, WAN capacity, jitter, audio clock drift, SDI output, hardware capture, repeat outage budget, real device authentication/revocation and production SRTLA receiver support remain required gates.

## Reproduce

Use prior pinned SRTLA build, Python 3, FFmpeg/libx264/AAC and libsrt-gnutls-dev. Compile shim:
```sh
g++ -std=c++17 -shared -Wl,--no-undefined -fPIC -O2 lab/srt_stream_shim.cpp -o /tmp/fredo_srt.so $(pkg-config --cflags --libs srt)
sudo unshare --net bash -c 'set -e; ip link set lo up; exec python3 "$1" --srtla-dir "$2" --shim "$3" --output "$4"' _ "$PWD/lab/srtla_av_continuity.py" "$SRTLA_DIR" /tmp/fredo_srt.so "$PWD/srtla-av-summary.json"
```

All endpoints loopback; no live user content or credential; only aggregate metrics published. The prior low-latency live SRTLA resilience tests and TCP-only protected spool remain independent, unmodified references.
