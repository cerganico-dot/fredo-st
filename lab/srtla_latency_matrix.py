"""Fredo ST low-latency matrix: real SRT over pinned SRTLA, two logical paths.

Run inside a network namespace containing loopback only. Never use a real stream.
The unsupported upstream SRTLA receiver is a lab dependency, not a deployment.
"""
import argparse
import collections
import concurrent.futures
import heapq
import json
import pathlib
import secrets
import selectors
import socket
import subprocess as sp
import tempfile
import threading
import time

UPSTREAM = "37862da3d0c13b46956efd3f88877053293d97d6"
PATHS = ("127.0.0.2", "127.0.0.3")
RATE = 30
SINK_SECONDS = 14
SOURCE_SECONDS = 22
CUTOFF = 4.0
RESTORE = 9.0


def data_packet(payload):
    # 16-byte minimum SRT header; control packets have their leading bit set.
    return len(payload) > 16 and not payload[0] & 0x80


class Relay(threading.Thread):
    """Two independent UDP return mappings with deterministic delay/drop rules."""
    def __init__(self, listen, receiver, scenario):
        super().__init__(daemon=True)
        self.selector = selectors.DefaultSelector()
        self.front = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.front.bind(("127.0.0.1", listen))
        self.front.setblocking(False)
        self.selector.register(self.front, selectors.EVENT_READ, None)
        self.receiver = ("127.0.0.1", receiver)
        self.scenario = scenario
        self.reverse = {}
        self.reg = set()
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.first_data = None
        self.cut = None
        self.at = collections.Counter()
        self.pq = []
        self.order = 0
        self.error = None

    def get_upstream(self, source):
        if source not in self.reverse:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.bind(("127.0.0.1", 0))
            s.connect(self.receiver)
            s.setblocking(False)
            self.reverse[source] = s
            self.selector.register(s, selectors.EVENT_READ, source)
        return self.reverse[source]

    def enqueue(self, payload, source, outbound, now):
        ip = source[0]
        if ip not in PATHS:
            return
        is_data = data_packet(payload)
        if outbound and is_data and self.first_data is None:
            self.first_data = now
        t = now - self.first_data if self.first_data is not None else -1
        phase = "registration" if t < 0 else "before" if t < CUTOFF else "during" if t < RESTORE else "after"
        if self.scenario == "blackout" and phase == "during" and self.cut is None:
            # Cut the more used path, not an idle connection.
            self.cut = max(PATHS, key=lambda p: self.at[(p, "before", "sent_data")])
        if outbound and is_data:
            self.at[(ip, phase, "offered_data")] += 1
        cut = (self.scenario == "blackout" and phase == "during" and ip == self.cut) or (self.scenario == "dual500" and CUTOFF <= t < CUTOFF + 0.5)
        # Blackout drops control and data both ways. Loss5 drops every 20th outbound
        # SRT payload, including retransmissions, only after media has started.
        randomlike = (self.scenario == "loss5" and outbound and is_data
                      and self.at[(ip, phase, "offered_data")] % 20 == 0)
        if cut or randomlike:
            self.at[(ip, phase, "dropped_datagrams")] += 1
            if outbound and is_data:
                self.at[(ip, phase, "dropped_data")] += 1
            return
        # Fixed round-trip delays 50 ms and 70 ms keep both windows in flight.
        delay = 0.025 if ip == PATHS[0] else 0.035
        self.order += 1
        heapq.heappush(self.pq, (now + delay, self.order, source, outbound, payload, phase, is_data))

    def run(self):
        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                while self.pq and self.pq[0][0] <= now:
                    due, _, source, outbound, payload, phase, is_data = heapq.heappop(self.pq)
                    if self.scenario in ("blackout", "dual500") and self.first_data is not None:
                        t = now - self.first_data
                        if (self.scenario == "blackout" and CUTOFF <= t < RESTORE and source[0] == self.cut) or (self.scenario == "dual500" and CUTOFF <= t < CUTOFF + 0.5):
                            self.at[(source[0], "during", "dropped_inflight")] += 1
                            continue
                    if outbound:
                        self.get_upstream(source).send(payload)
                        if is_data:
                            self.at[(source[0], phase, "sent_data")] += 1
                    else:
                        self.front.sendto(payload, source)
                        # Actual REG3 delivered to a sender path, not just sent.
                        if payload[:2] == b"\x92\x02":
                            with self.lock:
                                self.reg.add(source[0])
                delay = max(0, min(.015, self.pq[0][0] - now)) if self.pq else .015
                for event, _ in self.selector.select(delay):
                    try:
                        if event.data is None:
                            payload, source = self.front.recvfrom(65535)
                            self.enqueue(payload, source, True, time.monotonic())
                        else:
                            payload = event.fileobj.recv(65535)
                            self.enqueue(payload, event.data, False, time.monotonic())
                    except BlockingIOError:
                        pass
        except Exception as exc:
            self.error = type(exc).__name__
        finally:
            for s in self.reverse.values():
                s.close()
            self.front.close()
            self.selector.close()

    def wait_registered(self, seconds=12):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and self.error is None:
            with self.lock:
                if self.reg == set(PATHS):
                    return True
            time.sleep(.05)
        return False

    def report(self):
        return {p: {phase: {metric: self.at[(p, phase, metric)]
                            for metric in ("offered_data", "sent_data", "dropped_data",
                                           "dropped_datagrams", "dropped_inflight")}
                    for phase in ("before", "during", "after")} for p in PATHS}


def stop(proc):
    if proc is None:
        return None
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except sp.TimeoutExpired:
            proc.kill()
            proc.wait()
    return proc.returncode


def ready(proc, port):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and proc.poll() is None:
        report = sp.run(["ss", "-Huanp"], capture_output=True, text=True, check=True).stdout
        if any(f":{port} " in row and f"pid={proc.pid}," in row for row in report.splitlines()):
            return True
        time.sleep(.08)
    return False


def framehash(path):
    run = sp.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
                  "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "framemd5", "-"], capture_output=True, text=True,
                 timeout=20)
    if run.returncode:
        return []
    return [(int(row.split(",")[2]), row.split(",")[-1].strip()) for row in run.stdout.splitlines()
            if row and not row.startswith("#") and "," in row]


def monitor_progress(proc, updates):
    latest = -1
    for line in proc.stdout:
        if line.startswith("out_time_us="):
            try:
                value = int(line.split("=", 1)[1])
            except ValueError:
                continue
            if value > latest and value >= 0:
                latest = value
                updates.append((time.monotonic(), value))


def case(root, source, expected, binaries, scenario, base, latency_ms):
    d = root / scenario
    d.mkdir()
    ips = d / "paths.txt"
    ips.write_text("\n".join(PATHS) + "\n")
    output = d / "received.ts"
    key = secrets.token_hex(20)
    ff = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "warning"]
    opts = f"latency={latency_ms*1000}&lossmaxttl=40&enforced_encryption=1&pbkeylen=32&passphrase={key}"
    relay = Relay(base + 1, base + 2, scenario)
    relay.start()
    rx = tx = agg_tx = agg_rx = None
    updates = []
    monitor = None
    rxrc = txrc = None
    rxready = reg = False
    try:
        with (d/"rx.log").open("w") as rlog, (d/"tx.log").open("w") as tlog, \
             (d/"send.log").open("w") as slog, (d/"rec.log").open("w") as alog:
            rx = sp.Popen(ff+["-y", "-stats_period", "0.25", "-progress", "pipe:1",
                             "-i", f"srt://127.0.0.1:{base+3}?mode=listener&{opts}",
                             "-t", str(SINK_SECONDS), "-map", "0:v:0", "-c", "copy", str(output)],
                          stdout=sp.PIPE, stderr=rlog, text=True, bufsize=1)
            monitor = threading.Thread(target=monitor_progress, args=(rx, updates), daemon=True)
            monitor.start()
            rxready = ready(rx, base + 3)
            if rxready:
                agg_rx = sp.Popen([str(binaries/"srtla_rec"), str(base+2), "127.0.0.1", str(base+3)],
                                   stdout=alog, stderr=alog)
            if agg_rx and ready(agg_rx, base+2):
                agg_tx = sp.Popen([str(binaries/"srtla_send"), str(base), "127.0.0.1",
                                   str(base+1), str(ips)], stdout=slog, stderr=slog)
            if agg_tx and ready(agg_tx, base):
                reg = relay.wait_registered()
            if reg:
                tx = sp.Popen(ff+["-re", "-i", str(source), "-map", "0:v:0", "-c", "copy",
                                  "-f", "mpegts", f"srt://127.0.0.1:{base}?mode=caller&{opts}"],
                              stderr=tlog, stdout=sp.DEVNULL)
                try:
                    rx.wait(timeout=SOURCE_SECONDS + 10)
                except sp.TimeoutExpired:
                    pass
    finally:
        # User-space relay remains available during process shutdown.
        rxrc = stop(rx)
        txrc = stop(tx)
        stop(agg_tx)
        stop(agg_rx)
        relay.stop_event.set()
        relay.join(timeout=3)
        if monitor:
            monitor.join(timeout=2)
    actual = framehash(output) if output.exists() else []
    matched = len(actual) == len(expected) and actual == expected
    gaps = [b[0]-a[0] for a,b in zip(updates, updates[1:])]
    max_gap = round(max(gaps), 3) if gaps else None
    stats = relay.report()
    both_pre = all(stats[p]["before"]["sent_data"] >= 10 for p in PATHS)
    injected = sum(v["dropped_data"] for p in stats.values() for v in p.values())
    fault_ok = injected >= 5 if scenario == "loss5" else injected == 0
    survivor = None
    recovered = None
    if scenario == "blackout" and relay.cut:
        live = next(p for p in PATHS if p != relay.cut)
        survivor = stats[live]["during"]["sent_data"]
        recovered = stats[relay.cut]["after"]["sent_data"]
        fault_ok = stats[relay.cut]["during"]["dropped_data"] > 0 and survivor >= 10 and recovered >= 10
    if scenario == "dual500":
        # Both paths must actually lose outbound media, not merely control packets.
        fault_ok = all(stats[p]["during"]["dropped_data"] > 0 for p in PATHS)
    # No fabricated success: require both links actually carry media, the
    # impairment delivered, exact video frame sequence, and receiver completion.
    passed = (rxready and reg and relay.error is None and both_pre and fault_ok
              and rxrc == 0 and matched and len(updates) > 2 and max_gap is not None and max_gap <= 4)
    return dict(scenario=scenario, receiver_ready=rxready, registered_paths=sorted(relay.reg),
                path_packet_counts=stats, cut_path=relay.cut, surviving_path_during_cut=survivor,
                restored_path_after_cut=recovered, injected_data_loss=injected,
                receiver_rc=rxrc, sender_rc=txrc, frame_count=len(actual),
                expected_frames=len(expected), frame_hashes_match=matched,
                receiver_progress_updates=len(updates), max_receiver_progress_gap_seconds=max_gap,
                fault_delivered=fault_ok, latency_config_ms=latency_ms,
                relay_error=relay.error, both_paths_pre=both_pre, passed=passed)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--srtla-dir", required=True)
    parser.add_argument("--latency-ms", type=int, required=True, choices=(200,400,600,800,1200))
    parser.add_argument("--output", default="srtla-resilience-summary.json")
    cfg = parser.parse_args()
    binaries = pathlib.Path(cfg.srtla_dir).resolve()
    upstream = sp.run(["git", "-C", str(binaries), "rev-parse", "HEAD"],
                      capture_output=True, text=True, check=True).stdout.strip()
    if upstream != UPSTREAM:
        raise SystemExit("unexpected SRTLA commit")
    # Guard against accidental real-network exposure: only loopback.
    links = sp.run(["ip", "-j", "link", "show"], capture_output=True, text=True, check=True)
    if [r["ifname"] for r in json.loads(links.stdout)] != ["lo"]:
        raise SystemExit("run inside isolated loopback-only network namespace")
    result = dict(scope="real SRTLA binaries, two emulated loopback paths; NOT independent WANs, production qualification or Starlink+5G",
                  upstream=upstream, ffmpeg=sp.run(["ffmpeg", "-version"], capture_output=True,
                                                  text=True, check=True).stdout.splitlines()[0],
                  latency_ms=cfg.latency_ms, fault_interval_seconds=[CUTOFF, RESTORE], dual_outage_seconds=0.5, resolution="1280x720", fps=RATE, target_bitrate="2Mbps", checks=[])
    with tempfile.TemporaryDirectory(prefix="fredo-srtla-") as td:
        root = pathlib.Path(td)
        source = root/"source.ts"
        sp.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                f"testsrc2=size=1280x720:rate={RATE}", "-t", str(SOURCE_SECONDS), "-an",
                "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast", "-g", str(RATE), "-bf", "0", "-b:v", "2M", "-maxrate", "2M", "-bufsize", "2M",
                "-f", "mpegts", str(source)], check=True, timeout=90)
        hashes = framehash(source)
        expected = hashes[:SINK_SECONDS*RATE]
        if len(expected) != SINK_SECONDS*RATE or len({row[1] for row in expected}) != len(expected):
            raise RuntimeError("synthetic source frame control failed")
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(case, root, source, expected, binaries, s, 19600+10*i, cfg.latency_ms)
                       for i,s in enumerate(("healthy", "loss5", "blackout", "dual500"))]
            result["checks"] = [f.result() for f in futures]
    result["passed"] = all(c["passed"] for c in result["checks"])
    payload = json.dumps(result, indent=2)
    pathlib.Path(cfg.output).write_text(payload+"\n")
    print(payload)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
