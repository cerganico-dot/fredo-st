# Fredo ST multi-route SRT lab — 0.1

Native Fredo orchestration, using FFmpeg/libsrt as open-source media engine. No Larix, VLC, Bond Bunny or third-party relay is required for this bank. Each direction has its own SRT socket and secret, independent processes, restart watchdog and local status JSON. The example models EDGE, CORE_A and CORE_B on loopback. It is **not yet production, SDI, WAN qualification, hitless switching, or bonding**. The audio routes exercise transport only; microphones, IFB mixes, audio monitoring and echo cancellation are not implemented. Capture files are temporary test outputs, not a production playout path.

## Quick reproducible test

Requires Python 3 and FFmpeg/ffprobe with libsrt and libx264. Run `python test.py` from this directory. It creates ephemeral distinct keys, six actual encrypted SRT sessions with three logical nodes, distinct generated audio tones, 1080p29.97 video on MAIN/BUP/RETURN, independent IFB and two intercom legs. Temporarily disables MAIN; asserts other five receiver generations remain unchanged and media progress increases, then re-enables MAIN and verifies a fresh successful connection. Inspects each capture with ffprobe and audio-tone identity, decodes one second. The test does **not** count all origin frames or prove no glitches. Healthy local fan-out does not establish WAN or field performance.

## Deployment trial (private network only)

Copy `sample.json` and set each node address to the actual private reachable IPv4 address; configure unique port per receiver. Per-route keys (10–79 URL-safe characters, recommend 40 random hex characters) must be set securely in environment on the matching sender and receiver, never in the manifest. Do not open router ports. Restrict Windows/Linux firewalls to intended peer addresses; handle routing and VPN separately. Start nodes with separate working directories:

```
python node.py --manifest private.json --node EDGE --workdir edge-run --duration 60
python node.py --manifest private.json --node CORE_A --workdir core-a-run --duration 60
python node.py --manifest private.json --node CORE_B --workdir core-b-run --duration 60
```

Each trial is bounded to 1–600 s, saves MPEG-TS capture segments, and writes `status.json` in its working directory. At high bitrates verify disk capacity before running. `stop` file in a route directory disables only that local route; remove it to resume. `status.json` reports per-route state, restart generation, timestamp progress and FFmpeg-reported bitrate where available; it does not measure SRT RTT, packet retransmission, actual latency or full frame continuity. The server uses private addresses only, AES-256 enforced per route, and redacts generated secrets from child error files; local process arguments are visible to the local OS user. Multi-event supported through `event` and unique route identifiers; concurrent matches not yet qualified. Current profile encoder is H.264/AAC CBR, fixed ~0.5 s GOP, 4–22 Mbps, 1080p29.97/30/50/59.94/60, 720p30 fallback; only 1080p29.97 in this simultaneous bank. Source supports synthetic video/tone or local file with audio/video. Capture sinks and source abstraction are the intended boundary for later SDI in/out adapters. No SDI hardware or audio capture required for this test.
