# Fredo ST public-Internet feasibility (authenticated, fail closed)

A two-runner direct public UDP experiment is implemented in [srtla_wan.py](srtla_wan.py). This is a software test only, not a persistent VPN service. No client devices, real signals, or paid relay. It does not prove physical Starlink plus 5G diversity: the two logical SRTLA sender interfaces ride one encrypted overlay using one cloud external network per VM.

## Security and architecture

1. Each fresh GitHub runner generates an ephemeral RSA encryption keypair and WireGuard keypair. **Only RSA public key PEM** and peer-address metadata encrypted to the counterpart's public key (RSA-OAEP) are published as short-lived artifacts. No raw IP, port, SRT or WireGuard private key, raw packets, logs or media in public artifacts.
2. Each runner performs a few IPv4 STUN binding requests (only mapping discovery, no media) using Cloudflare's documented free public STUN service. This does not itself establish that the runner accepts peer traffic. The artifact recipient is the exact peer role of the same GitHub run/attempt.
3. The two runners attempt direct WireGuard handshakes. Allowed IPs are exactly the counterpart's inner addresses; no default route, no public unencrypted listeners, no TURN relay. WireGuard is born in the outer namespace and moved into a namespace with just lo and fwg0 so only its authenticated outer UDP packets can reach public network. SRTLA and encrypted SRT stay strictly inside.
4. If NAT/firewall blocks direct handshake, **do not send media and do not claim WAN success**. If direct handshake succeeds on both separate VMs with globally addressed, distinct STUN endpoints, the test attempts 20 seconds of 640x360/25fps H.264 synthetic silent media using two logical sender aliases in the authenticated overlay. The receiver counts actual large datagrams by both aliases. The independent verdict checks exactly 500 decoded frames' hashes, relative PTS, duration, and both logical paths.
5. The workflow archives only sanitized endpoint/verdict JSON and deletes ephemeral keys, media and raw logs. Timeout/cleanup is bounded.

## Provider checks

- [GitHub-hosted WireGuard overlay documentation](https://docs.github.com/en/actions/how-tos/manage-runners/github-hosted-runners/connect-to-a-private-network/connect-with-wireguard) describes using an independently reachable endpoint; it does not promise peer-to-peer inbound reachability between ordinary hosted runners.
- [GitHub artifacts v4](https://blog.github.com/changelog/2023-12-14-github-actions-artifacts-v4-is-now-generally-available/) supports immediate artifact availability. GitHub token never sent to redirected signed storage URL.
- [Cloudflare STUN FAQ](https://developers.cloudflare.com/realtime/turn/faq/) confirms public STUN is free. TURN is not used: its API needs credentials and some usage is billed. STUN probes only.
- [WireGuard namespaces design](https://www.wireguard.com/netns/) describes retaining the encrypted UDP socket in the original namespace.
- [Render Web Services](https://render.com/docs/web-services) expose HTTP(S), not a directly reachable public UDP socket. A WebSocket relay would change transport characteristics and is deliberately not represented as a native UDP WAN test.
- [GitHub terms for Actions](https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features) restrict runners to project-related workflows; this is a bounded project transport test, not serving traffic indefinitely.

## Reusable authorized two-endpoint harness (if hosted-to-hosted reachability fails)

Two Linux endpoints under the owner's control with real Internet access, WireGuard kernel support, FFmpeg built with libsrt, iproute2, tcpdump, compiler, GNU make and git. One endpoint must have an inbound UDP port reachable from the other endpoint (public IP or authenticated upstream port mapping). Both endpoints must be permitted to communicate. No public SRTLA listeners. Additional third-party service or device approval may be needed; this harness does not provision one.

1. On both endpoints, build pinned BELABOX/srtla at `37862da3d0c13b46956efd3f88877053293d97d6`; keep private keys on their respective endpoint (`umask 077; wg genkey > /secure/device.key; wg pubkey < /secure/device.key > /secure/device.pub`). Exchange **public** keys and authorized endpoint address/port over the owner's trusted channel; never upload private keys.
2. On each endpoint create namespace and encrypted interface: `sudo ip netns add fredowan; sudo ip link add fwg0 type wireguard; sudo ip link set fwg0 netns fredowan; sudo ip -n fredowan link set lo up`. Sender addresses `10.203.41.1/24`, `10.203.41.2/24`; receiver address `10.203.41.10/24`; use `sudo ip -n fredowan address add ADDRESS/24 dev fwg0` for each.
3. Configure one authenticated peer: `sudo ip netns exec fredowan wg set fwg0 private-key /secure/device.key listen-port 51821 peer PEER_PUBLIC_KEY allowed-ips EXACT_PEER_IPS endpoint AUTHORIZED_REMOTE_PUBLIC_IP:UDP_PORT persistent-keepalive 5`; sender allowed IP `10.203.41.10/32`, receiver allowed `10.203.41.1/32,10.203.41.2/32`. If receiver reachable and sender NATed, receiver can omit endpoint and learn it from sender's handshake. `sudo ip -n fredowan link set fwg0 mtu 1380 up`. No public interface inside namespace; no default route.
4. Confirm authenticated `wg show fwg0 latest-handshakes` inside both namespaces and a tunnel ping between the two inner endpoints. Do not log peer endpoints/private keys.
5. Generate a fresh synthetic-test SRT key (40 hex chars, e.g. `openssl rand -hex 20 > /secure/temporary-media.key` restricted 0600) and securely provide the same key to the two test processes. Create private work directories. Start receiver first, then sender (within 5–10s):
   ```sh
   sudo ip netns exec fredowan python3 /absolute/path/lab/srtla_wan.py --phase media \
       --role receive --folder /private/fredo-receiver --srtla-dir /build/srtla \
       --secret-file /secure/temporary-media.key --output /private/receiver-summary.json
   sudo ip netns exec fredowan python3 /absolute/path/lab/srtla_wan.py --phase media \
       --role send --folder /private/fredo-sender --srtla-dir /build/srtla \
       --secret-file /secure/temporary-media.key --output /private/sender-summary.json
   ```
   Compare `source.digest` from sender to `received.digest` at receiver, check strict decode / exactly 500 frames, two logical path counters >10 and successful receiver close. Record measured tunnel RTT and actual ISP/endpoint setup separately; logical alias count does not establish independent ISPs. Delete test directories and ephemeral keys; remove namespace after test (`sudo ip netns delete fredowan`).
6. To validate actual independent Starlink/5G links, bind each logical path via a separate authenticated WireGuard tunnel routed out its own physical interface / ISP, with independently reachable peer ports, then add controlled single-link interruptions and restoration. The current test does not prove that topology.

## Verified public-Internet result (2026-12-25)

**PASS** — [run 51827225183](https://github.com/cerganico-dot/fredo-st/actions/runs/51827225183), verdict job 160227989498, artifact 17864432881. [Permanent sanitized JSON](evidence/2026-12-25-wan-direct-pass.json).

| Measured gate | Result |
|---|---|
| Separate Linux kernel boot identities, salted for current run | distinct |
| Globally-addressed STUN IPv4 candidates at both endpoints | distinct |
| Authenticated WireGuard handshakes | both peers established |
| First authenticated ping RTT | 101 ms sender / 338 ms receiver (startup observation, not steady-state median) |
| Frame continuity on remote runner | 500/500 strict decoded frames; exact frame hash, normalized relative PTS and duration digest |
| Both SRTLA sender aliases carry actual media-size UDP | 1,998 and 2,144 large datagrams observed at receiver |
| WireGuard transfer counters | sender 180,268 received / 6,128,180 sent bytes, receiver 6,128,180 received / 180,416 sent bytes |
| Receiver process / comparison | 0 / PASS |
| Sender process exit | 251 reported, after finite receiver session; no strict sender-zero claim |

The first attempt [run 51827018088](https://github.com/cerganico-dot/fredo-st/actions/runs/51827018088) obtained STUN candidates and exchanged RSA envelopes, but its conservative hostname-only identity guard rejected both generic runner hostnames before any WireGuard connection. [First failure preserved](evidence/2026-12-25-wan-first-guard.json). The second attempt improved that guard with a salted kernel boot identity and explicit distinct public IPv4 check before the encrypted media validation. It did not remove security or frame-integrity gates.

**What is proven:** genuine public UDP Internet connectivity between two independently identified hosted-runner endpoints, authenticated tunnel, real SRTLA + encrypted SRT synthetic video, remote exact decoded frames, two logical sender paths inside the tunnel.

**What is not proven:** physical independent WAN uplinks, Starlink/5G, HD or longer endurance on these Internet endpoints, forced outage/reconnect across Internet, glass-to-glass latency, stable production address or production-supported receiving software. No private material, keys, raw media or actual public addresses were retained.

Next: run a real WAN link fault and restoration scenario, then separate two WireGuard outer tunnels per endpoint and bind them to physically different ISPs for actual link diversity. Preserve the existing loopback HD qualification separately.
