"""Fredo ST: bounded localhost UDP impairment and wire-marker test.
This is neither a physical-link bonding test nor a complete security audit.
Uses generated video, ephemeral keys, and no private network endpoints.
"""
import argparse
import json
import pathlib
import secrets
import socket
import subprocess
import tempfile
import threading
import time

FF = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
FRAMES = 150


def run(args, timeout=30):
    return subprocess.run(args, check=True, capture_output=True, timeout=timeout)


def frame_hashes(path):
    out = run(FF + ["-i", str(path), "-map", "0:v:0", "-frames:v",
                    str(FRAMES), "-f", "framemd5", "-"]).stdout.decode()
    return [line.split(",")[-1].strip() for line in out.splitlines()
            if line and not line.startswith("#")]


class Relay:
    def __init__(self, destination, marker, outage):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.05)
        self.port = self.sock.getsockname()[1]
        self.destination = destination
        self.marker = marker
        self.outage = outage
        self.client = None
        self.first = None
        self.stop = threading.Event()
        self.stats = dict(datagrams=0, data_datagrams=0, dropped=0,
                          dropped_data_datagrams=0, marker_datagrams=0)
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def loop(self):
        while not self.stop.is_set():
            try:
                packet, origin = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            if origin == self.destination:
                target = self.client
            else:
                self.client = origin
                target = self.destination
            if self.first is None:
                self.first = time.monotonic()
            elapsed = time.monotonic() - self.first
            data = bool(packet) and not (packet[0] & 0x80)
            self.stats["datagrams"] += 1
            self.stats["data_datagrams"] += int(data)
            self.stats["marker_datagrams"] += int(self.marker in packet)
            if self.outage and 2.5 <= elapsed < 3.25:
                self.stats["dropped"] += 1
                self.stats["dropped_data_datagrams"] += int(data)
                continue
            if target:
                self.sock.sendto(packet, target)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(timeout=2)
        self.sock.close()


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def close_process(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def trial(root, source, reference, marker, encrypted, outage):
    label = "encrypted_outage" if outage else "clear_control"
    target = root / (label + ".ts")
    port = free_port()
    key = secrets.token_hex(20)
    opts = "&latency=2500000&tlpktdrop=0"
    if encrypted:
        opts += "&enforced_encryption=1&pbkeylen=32&passphrase=" + key
    rx = tx = None
    status = None
    with Relay(("127.0.0.1", port), marker, outage) as relay:
        try:
            rx = subprocess.Popen(FF + ["-i", f"srt://127.0.0.1:{port}?mode=listener" + opts,
                                  "-map", "0:v:0", "-frames:v", str(FRAMES),
                                  "-c", "copy", "-f", "mpegts", str(target)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(.5)
            tx = subprocess.Popen(FF + ["-re", "-i", str(source), "-map", "0:v:0",
                                  "-c", "copy", "-f", "mpegts",
                                  f"srt://127.0.0.1:{relay.port}?mode=caller" + opts],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                status = rx.wait(timeout=22)
            except subprocess.TimeoutExpired:
                status = "timeout"
        finally:
            close_process(tx)
            close_process(rx)
    try:
        received = frame_hashes(target)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        received = []
    same = len(received) == FRAMES and received == reference
    marker_at_receiver = target.exists() and marker in target.read_bytes()
    stats = relay.stats
    passed = (status == 0 and same and marker_at_receiver and
              stats["data_datagrams"] > 0 and
              (stats["marker_datagrams"] == 0 and stats["dropped_data_datagrams"] > 0
               if encrypted else stats["marker_datagrams"] > 0))
    return dict(case=label, receiver_exit=status, expected_frames=FRAMES,
                received_frames=len(received), identical_decoded_frames=same,
                marker_at_receiver=marker_at_receiver, **stats, passed=passed)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="srt-resilience-summary.json")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="fredo-srt-") as folder:
        root = pathlib.Path(folder)
        source = root / "source.ts"
        marker = ("FREDO_SYNTHETIC_" + secrets.token_hex(16)).encode()
        run(FF + ["-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25",
                  "-t", "9", "-c:v", "libx264", "-threads", "1",
                  "-preset", "ultrafast", "-g", "25", "-an", "-bsf:v",
                  "h264_metadata=sei_user_data=1234567890abcdef1234567890abcdef+" + marker.decode(),
                  "-f", "mpegts", str(source)])
        assert marker in source.read_bytes()
        reference = frame_hashes(source)
        assert len(reference) == FRAMES
        cases = [trial(root, source, reference, marker, False, False),
                 trial(root, source, reference, marker, True, True)]
    result = dict(scope="local UDP relay, SRT only; not bonding or real WAN",
                  impairment_seconds=0.75, srt_latency_seconds=2.5,
                  ffmpeg=run(["ffmpeg", "-version"]).stdout.decode().splitlines()[0],
                  cases=cases, passed=all(case["passed"] for case in cases))
    pathlib.Path(args.output).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
