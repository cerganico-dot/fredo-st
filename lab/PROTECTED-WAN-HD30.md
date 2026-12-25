# Fredo ST — protected 30-minute public-WAN HD qualification: PASS

25 December 2026. [CI run 51842251759](https://github.com/cerganico-dot/fredo-st/actions/runs/51842251759), sender job 160275484778, receiver job 160275485046, verdict 160293549575. All ten checks and all ten fault windows passed; artifact 17872018004. [Full sanitized evidence](evidence/2026-12-25-protected-wan-hd30-pass.json).

- Two distinct hosted VMs and distinct public IPv4 STUN candidates, authenticated WireGuard. Actual 1801.006 seconds sender media activity. 1080p50 H.264/AAC synthetic source.
- 90,000/90,000 frames, 84,376/84,376 decoded audio frames, 86,401,024 PCM samples exactly; identical TS bytes (1,861,899,172), hashes and frame/PTS. Marker max offset unchanged 1.333 ms, 1,798 interior marker pairs.
- 1800/1800 durable segments ACKed and released, zero pending/alarms, one intentionally lost ACK and idempotent duplicate. 22 sender sessions, 16 connection failures recovered; 7 receiver sessions; both endpoints process rc0, decoder rc0, SRTLA controlled shutdown rc -15.
- Source mean 8.275 Mbps, configured recovery rate cap 41.375 Mbps, sender encrypted tunnel transmitted 1,978,774,828 bytes (not separate ARQ count). Both logical routes received large media datagrams (702,595 / 717,037).
- Five 19-second total and five 8-second single-route faults, actual dropped traffic and surviving path verified. Full outage first arrivals 1.807–1.827 s after link restoration, all outage chunks 5.950–8.672 s; arrival lag <=2.5s returned in 7.039–10.418s. Single-path outage media delivery 0.286–0.301s.
- Fixed playout delay 50 s, minimum observed margin 27.811 s; max sampled clock error 0.068 s across 30 minutes, remaining corrected margin >=27.743 s. Max playout lateness 0.005 s. Peak spool 22 segments / 22,753,452 bytes.

| Fault | All cut chunks received after restoration | Arrival lag back <=2.5s |
|---|---:|---:|
| full_1 | 8.672s | 10.418s |
| single_1 | 0.301s | 1.284s |
| full_2 | 5.958s | 7.041s |
| single_2 | 0.295s | 1.294s |
| full_3 | 5.950s | 7.039s |
| single_3 | 0.290s | 1.282s |
| full_4 | 5.961s | 7.062s |
| single_4 | 0.289s | 1.281s |
| full_5 | 5.964s | 7.055s |
| single_5 | 0.286s | 1.270s |

This is a genuine public WAN between hosted VMs but cuts were controlled logical routes within one tunnel. Not certification of independent Starlink/4G/5G physical links, SDI, low-latency operation or uptime. Separate negative controls remain documented in preceding labs. No paid infrastructure.

## Original protocol
Finite extension of the proven 65-second HD public WAN: [51841453345](https://github.com/cerganico-dot/fredo-st/actions/runs/51841453345). The predeclared protocol required the CI verdict. Separate lab branch, free public CI, no paid services or user equipment.

Two independent hosted Linux runner VMs with distinct boot hashes and globally addressed STUN IPv4; ephemeral RSA-encrypted signaling and direct mutually authenticated WireGuard, only lo and WireGuard in media namespace. Two SRTLA logical aliases within one authenticated tunnel (not two physical ISPs). Wrapped SRT Live Message mode, durable SHA-256 sequence ACKs and bounded replay. Source generates synthetic 1080p50 H264 8M + AAC 48k nonmusical pulses; 1800s at actual capture cadence; 90,000 video frames. Delay fixed 50s, catch-up cap five times source average byte rate. Source pre-generation and validation within authenticated session; sender and receiver free disk >=9 GiB; 75-minute CI wall cap and media subprocess timeout 4300s. Receive wait max 2100s for source preparation. Neither raw media nor keys uploaded.

Predeclared fault schedule: full bidirectional blackouts (19s) at 12, 300, 650, 1050, 1450s; alternate single logical route blackouts (8s) at 120, 475, 850, 1250, 1680s. Full faults use inner WireGuard netem egress + ingress matchall drop; single route selective src/dst IP filter, outer authentication remains intact. Capture timestamps count large media datagrams by logical source during fault windows (0.3s inset to reduce clock-edge uncertainty). Both directions measured drops in full faults; actual egress drops and surviving-path datagrams with zero large packets on cut path in single faults. All cut-window chunks delivered and arrival lag returns to <=2.5s before next fault. A lost durable ACK requires idempotent replay. At least six reopened sender and receiver sessions. End-to-end frame/PTS/audio PCM hashes and complete TS byte equality, 1800 acked/released, no pending/alarms, decoder success and expected process shutdown. Clock bound sampled using sender request/receiver commit/sender ACK in each of 30 capture minutes (best conservative bound within minute; not an independent GPS clock test); margin after maximum sampled error >=5 seconds. No claim of physical ISP independence, SDI, or guaranteed uptime. This long test has no negative-control run because short and prior laboratory negative control preserved separately. Any setup/fault gate failure must be reported, not silently downgraded.