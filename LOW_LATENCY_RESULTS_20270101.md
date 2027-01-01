# Low latency artifact audit — 2027-01-01 03:22 ART
Run https://github.com/cerganico-dot/fredo-st/actions/runs/52657858570. All three ZIPs downloaded and SHA256 matched GitHub metadata. Each cell: decoded frames / 420, hash match and qualification.

| Scenario | 200 ms | 400 ms | 1200 ms |
|---|---|---|---|
| Healthy | 420 pass | 420 pass | 420 pass |
| 5% loss | 420 pass | 420 pass | 420 pass |
| Single path cut 5s | 135 fail | 420 pass | 420 pass |
| Dual cut 0.5s | 134 fail | 134 fail | 420 pass |

Injected data losses in same order: 200ms 0/176/271/112; 400ms 0/176/301/107; 1200ms 0/187/275/114. All faults reported delivered; all passing cases hash match true; failed cases false. All receiver rc 0, sender rc 255; exit code alone is not evidence of continuity. No inconclusive cases in report gates, but physical applicability unqualified. 9/12 pass. 720p30, 2 Mbps, 14s, emulated paths. No E2E latency, physical ISP, audio or HD certification. Keep 1200ms as reference only; 400ms candidate for single-path fault, not dual outage. Do not rerun unchanged matrix.
Artifacts: [200](https://github.com/cerganico-dot/fredo-st/actions/runs/52657858570/artifacts/18201403125), [400](https://github.com/cerganico-dot/fredo-st/actions/runs/52657858570/artifacts/18202078753), [1200](https://github.com/cerganico-dot/fredo-st/actions/runs/52657858570/artifacts/18201398180).

Next field gate: audit pinned Bond Bunny source/APK and permissions, verify private authenticated reachable SRTLA receiver before exposing any traffic. Use synthetic numbered source, 720p30 initially, Wi-Fi/Starlink and cellular simultaneously, per-interface counters and independently verified uplinks, alternate cuts, record source and receiver hashes/PTS and actual latency. No physical execution yet. Separate PC/tablet dual reception from transmitter bonding. No new paid resources or merges.
