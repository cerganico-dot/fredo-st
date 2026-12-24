# fredo-st
Open Source Broadcast and Remote Production Platform

Fredo ST is an experimental open-source remote broadcast and production platform. The goal is secure SRT/RIST transport, resilient bonding across links such as Starlink and 4G/5G, and private intercom/IFB for production crews.

## Current milestone: transport security

- [Transport lab and reproducible test instructions](tests/README.md)
- [Local ingress tests: 8/8](tests/evidence/2026-12-24-loopback.json)
- [Local viewer access tests: 8/8](tests/evidence/2026-12-24-viewer-loopback.json)
- [Independent GitHub Actions results](https://github.com/cerganico-dot/fredo-st/actions/workflows/transport-security.yml)

This is a laboratory, not an installable production release. Two-endpoint network security, bonding, intercom, IFB, per-device authentication and SDI testing are not yet complete. No private material or real credentials are used in the tests.
