# Fredo ST transport lab

## Run locally

Debian 13, FFmpeg 7.1.6-0+deb13u1 with libsrt and librist, Python 3 and iproute2:

```sh
python3 tests/security_test.py --output security-summary.json
python3 tests/viewer_test.py --output viewer-summary.json
```

The test generates ephemeral keys, silent test video and loopback traffic only. It confirms each listener has actually bound its UDP socket; a matching-key video must yield at least 50 decodable frames and exit successfully. Negative cases require no received bytes and receiver-side evidence that traffic was rejected/ignored. Matching-key controls bracket the negative cases on the same port. Invalid protocol options fail the check, and any failed verdict exits nonzero. Raw logs, keys and video are temporary; the report contains only normalized diagnostics.

## Results (2026-12-24)

[Local machine evidence](evidence/2026-12-24-loopback.json): 8/8 checks, four matching-key transfers of 75 frames each, four unauthorized sender attempts with zero received bytes. RIST wrong-secret evidence is malformed decrypted RTP followed by disabled/ignored processing, not a cryptographic identity proof. RIST clear communication was explicitly ignored. The earlier URL parameter `encryption=256` was reported invalid by librist; the corrected test passes FFmpeg's `-encryption 256 -secret ...` options to the appropriate input/output directly. The earlier reported 6/6 result alone therefore could not certify the requested encryption configuration.

[Viewer loopback evidence](evidence/2026-12-24-viewer-loopback.json): 8/8 additional checks with the sender listening; unauthorized viewers received zero bytes and controls decoded 65–75 frames. Total 16/16 loopback checks across both directions. [GitHub Actions run 2](https://github.com/cerganico-dot/fredo-st/actions/runs/51687227375) confirmed the ingress suite independently on the same FFmpeg build. [GitHub Actions run 3](https://github.com/cerganico-dot/fredo-st/actions/runs/51687374711) independently passed all 16 checks; both sanitized summaries were uploaded (artifact 17809910385). All eight unauthorized sender/viewer attempts produced zero received bytes; matching keys decoded 65–75 frames.

This is loopback transport validation, not a production security audit. It does not yet certify packet capture confidentiality, authentication/revocation per device, or two separate Internet endpoints. No real stream is exposed.

## Next gates

1. Combined free public CI passed; preserve these regression checks.
2. Packet capture with a known synthetic marker.
3. Two authorized network endpoints, direct UDP, NAT/firewall and loss metrics. An HTTP-only reverse proxy is not a public UDP receiver.
4. Bonding (SRTLA) with independent links and interruption tests; then isolated intercom and IFB, device identities, revocation, and web access controls.

No paid infrastructure and no private signals in CI.
