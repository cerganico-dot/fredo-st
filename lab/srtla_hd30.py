"""Fredo ST prolonged and reconnect lab. Loopback only; synthetic video only.

Network header measurements use SRT MSGNO_REXMIT bit 26 of word 1
(https://github.com/Haivision/srt/blob/master/srtcore/packet.h).
They record actual packet observations rather than inferring retransmission from
received frames. No raw datagrams, credentials, or media are retained.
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

from srtla_resilience import UPSTREAM, PATHS, RATE, Relay, data_packet, monitor_progress, ready, stop

LATENCY_MS = 3000
SOAK_SECONDS = 1800
OUTAGE_START = 13.0
OUTAGE_END = 32.0
WATCHDOG_SECONDS = 7.0
BACKOFF = (1.0, 2.0, 4.0)
RECONNECT_FRAMES = 450     # 18s at 25fps


class ExperimentClock:
    def __init__(self):
        self.zero = None
        self.lock = threading.Lock()

    def elapsed(self, now, start=False):
        with self.lock:
            if self.zero is None and start:
                self.zero = now
            return None if self.zero is None else now - self.zero


class MeasuredRelay(Relay):
    def __init__(self, listen, receiver, scenario, clock, windows):
        super().__init__(listen, receiver, scenario)
        self.clock = clock
        self.windows = windows
        self.sequence_drops = {}
        self.recovered_sequences = {}
        self.rtx = collections.Counter()
        self.nak = 0
        self.window_counts = collections.Counter()
        self.first_after = {}
        self.last_before = {}
        self.rx_control = collections.Counter()

    def phase(self, elapsed):
        if elapsed is None:
            return "registration", ()
        for name, start, end, paths in self.windows:
            if start <= elapsed < end:
                return name, paths
        return "ordinary", ()

    def enqueue(self, payload, source, outbound, now):
        ip = source[0]
        if ip not in PATHS:
            return
        is_data = data_packet(payload)
        elapsed = self.clock.elapsed(now, outbound and is_data)
        if outbound and is_data and self.first_data is None:
            self.first_data = now
        phase, cut = self.phase(elapsed)
        rexmit = False
        sequence = None
        if outbound and is_data:
            self.at[(ip, phase, "offered_data")] += 1
            self.rtx["offered_data"] += 1
            sequence = (int.from_bytes(payload[12:16], "big"),
                        int.from_bytes(payload[0:4], "big") & 0x7fffffff)
            rexmit = bool(int.from_bytes(payload[4:8], "big") & (1 << 26))
            if rexmit:
                self.rtx["rexmit_offered"] += 1
            self.window_counts[(ip, phase, "data_offered")] += 1
        if not outbound and payload[:2] == b"\x80\x03":
            self.nak += 1
        # Deterministic 5% sustained loss plus three-packet burst every 500
        # outbound media datagrams per route. Full path blackout drops all
        # UDP traffic in both directions, including registration.
        serial = self.at[(ip, "all", "data_serial")]
        if outbound and is_data:
            serial += 1
            self.at[(ip, "all", "data_serial")] = serial
        randomlike = (self.scenario == "soak" and outbound and is_data and
                      (serial % 20 == 0 or serial % 500 in (1, 2, 3)))
        if ip in cut or randomlike:
            self.at[(ip, phase, "dropped_datagrams")] += 1
            if outbound and is_data:
                self.at[(ip, phase, "dropped_data")] += 1
                self.rtx["data_dropped"] += 1
                self.window_counts[(ip, phase, "data_dropped")] += 1
                if rexmit:
                    self.rtx["rexmit_dropped"] += 1
                self.sequence_drops.setdefault(sequence, now)
            return
        delay = 0.025 if ip == PATHS[0] else 0.035
        # bounded deterministic jitter on live media, without changing control.
        if self.scenario == "soak" and outbound and is_data:
            delay += (serial % 7)*0.001
        self.order += 1
        heapq.heappush(self.pq, (now + delay, self.order, source, outbound, payload,
                                 phase, is_data, sequence, rexmit))

    def run(self):
        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                while self.pq and self.pq[0][0] <= now:
                    _, _, source, outbound, payload, phase, is_data, sequence, rexmit = heapq.heappop(self.pq)
                    ip = source[0]
                    elapsed = self.clock.elapsed(now)
                    live_phase, cut = self.phase(elapsed)
                    if ip in cut:
                        self.at[(ip, live_phase, "dropped_inflight")] += 1
                        if outbound and is_data:
                            self.rtx["data_dropped"] += 1
                            self.window_counts[(ip, live_phase, "data_dropped")] += 1
                            if rexmit:
                                self.rtx["rexmit_dropped"] += 1
                            self.sequence_drops.setdefault(sequence, now)
                        continue
                    if outbound:
                        self.get_upstream(source).send(payload)
                        if is_data:
                            self.at[(ip, live_phase, "sent_data")] += 1
                            self.window_counts[(ip, live_phase, "data_forwarded")] += 1
                            self.rtx["data_forwarded"] += 1
                            if rexmit:
                                self.rtx["rexmit_forwarded"] += 1
                                if sequence in self.sequence_drops:
                                    self.recovered_sequences.setdefault(sequence, now-self.sequence_drops[sequence])
                            if elapsed is not None:
                                for name, start, end, paths in self.windows:
                                    if ip in paths and elapsed < start:
                                        self.last_before[(name, ip)] = elapsed
                                    if ip in paths and elapsed >= end:
                                        self.first_after.setdefault((name, ip), elapsed-end)
                    else:
                        self.front.sendto(payload, source)
                        if payload[:2] == b"\x92\x02":
                            with self.lock:
                                self.reg.add(ip)
                                self.rx_control[(ip, live_phase, "registration_response")] += 1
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

    def summary(self):
        phases = ["ordinary", "registration"] + [w[0] for w in self.windows]
        recoveries = sorted(self.recovered_sequences.values())
        # Unique initially dropped sequences for which a retransmission-marked
        # data packet subsequently reached the upstream UDP socket.
        return dict(
            registered_paths=sorted(self.reg),
            error=self.error,
            packet_counts=dict(self.rtx),
            observed_nak_control=self.nak,
            unique_sequences_observed_dropped=len(self.sequence_drops),
            unique_dropped_sequences_retransmitted_forwarded=len(recoveries),
            retransmit_recovery_seconds=dict(
                median=round(recoveries[len(recoveries)//2], 3) if recoveries else None,
                p95=round(recoveries[min(len(recoveries)-1, int(.95*len(recoveries)))], 3) if recoveries else None,
                maximum=round(max(recoveries), 3) if recoveries else None),
            phases={p: {phase:{n:self.window_counts[(p,phase,n)] for n in
                                ("data_offered","data_dropped","data_forwarded")}
                         for phase in phases} for p in PATHS},
            windows=[dict(name=name, start=start, end=end, cut_paths=list(paths),
                 first_media_after_restore_seconds={ip:round(self.first_after[(name,ip)],3)
                     if (name,ip) in self.first_after else None for ip in paths})
                     for name,start,end,paths in self.windows])


def framehash(path):
    if not path.exists():
        return []
    run = sp.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
                  "-map", "0:v:0", "-f", "framemd5", "-"], capture_output=True, text=True,
                 timeout=1500)
    if run.returncode:
        return []
    rows = [row.split(",") for row in run.stdout.splitlines()
            if row and not row.startswith("#") and "," in row]
    if not rows:
        return []
    first_pts = int(rows[0][2])
    return [(int(row[2])-first_pts, int(row[3]), row[-1].strip()) for row in rows]


def session(root, source, expected, binaries, scenario, base, clock, windows, sink_seconds,
            watchdog=False):
    root.mkdir()
    ips = root/"paths.txt"
    ips.write_text("\n".join(PATHS)+"\n")
    output = root/"received.ts"
    key = secrets.token_hex(20)
    ff = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "warning"]
    opts = (f"latency={LATENCY_MS*1000}&lossmaxttl=40&enforced_encryption=1&"
            f"pbkeylen=32&passphrase={key}")
    relay = MeasuredRelay(base+1, base+2, scenario, clock, windows)
    relay.start()
    rx = tx = agg_tx = agg_rx = None
    updates = []
    monitor = None
    rxready = reg = False
    reason = "setup_failed"
    start = time.monotonic()
    started_stream = None
    try:
        with (root/"rx.log").open("w") as rlog, (root/"tx.log").open("w") as tlog, \
             (root/"send.log").open("w") as slog, (root/"rec.log").open("w") as alog:
            rx = sp.Popen(ff+["-y", "-stats_period", "0.25", "-progress", "pipe:1",
                 "-i", f"srt://127.0.0.1:{base+3}?mode=listener&{opts}",
                 "-t", str(sink_seconds), "-map", "0:v:0", "-c", "copy", str(output)],
                 stdout=sp.PIPE, stderr=rlog, text=True, bufsize=1)
            monitor = threading.Thread(target=monitor_progress, args=(rx,updates), daemon=True)
            monitor.start()
            rxready = ready(rx, base+3)
            if rxready:
                agg_rx = sp.Popen([str(binaries/"srtla_rec"), str(base+2), "127.0.0.1", str(base+3)],
                                  stdout=alog, stderr=alog)
            if agg_rx and ready(agg_rx, base+2):
                agg_tx = sp.Popen([str(binaries/"srtla_send"), str(base), "127.0.0.1",
                                   str(base+1), str(ips)], stdout=slog, stderr=slog)
            if agg_tx and ready(agg_tx, base):
                reg = relay.wait_registered(seconds=16)
            if reg:
                tx = sp.Popen(ff+["-re", "-i", str(source), "-map", "0:v:0", "-c", "copy",
                          "-f", "mpegts", f"srt://127.0.0.1:{base}?mode=caller&{opts}"],
                          stderr=tlog, stdout=sp.DEVNULL)
                started_stream = time.monotonic()
                deadline = started_stream + sink_seconds + 25
                reason = "timeout"
                while time.monotonic() < deadline:
                    now = time.monotonic()
                    if rx.poll() is not None:
                        reason = "receiver_exit"
                        break
                    if watchdog and tx.poll() is not None:
                        reason = "sender_exit"
                        break
                    if watchdog and updates and now-updates[-1][0] >= WATCHDOG_SECONDS:
                        reason = "receiver_progress_stall_watchdog"
                        break
                    if watchdog and not updates and now-started_stream >= 15:
                        reason = "receiver_no_progress_watchdog"
                        break
                    time.sleep(.1)
    finally:
        rxrc = stop(rx)
        txrc = stop(tx)
        stop(agg_tx)
        stop(agg_rx)
        relay.stop_event.set()
        relay.join(timeout=3)
        if monitor:
            monitor.join(timeout=2)
    ended = time.monotonic()
    actual = framehash(output)
    gaps = [b[0]-a[0] for a,b in zip(updates, updates[1:])]
    summary = relay.summary()
    summary.update(
        session_elapsed_seconds=round(ended-start,3), setup_seconds=round(started_stream-start,3)
        if started_stream else None, receiver_ready=rxready, registered=reg, exit_reason=reason,
        receiver_rc=rxrc,sender_rc=txrc,frame_count=len(actual),expected_frames=len(expected),
        frame_hashes_match=actual==expected,
        receiver_progress_updates=len(updates),
        first_progress_at_fault_clock_seconds=round(updates[0][0]-clock.zero,3) if updates and clock.zero else None,
        last_progress_at_fault_clock_seconds=round(updates[-1][0]-clock.zero,3) if updates and clock.zero else None,
        receiver_max_progress_gap_seconds=round(max(gaps),3) if gaps else None,
        first_progress_at_session_seconds=round(updates[0][0]-start,3) if updates else None)
    return summary


def soak(root, source, hashes, binaries, duration):
    windows = [(f"cut_{i+1}", duration*frac, duration*frac+(8.0 if i%3 else 12.0), (PATHS[i%2],))
               for i,frac in enumerate((.08,.15,.22,.29,.36,.43,.50,.57,.64,.71,.78,.85))]
    result = session(root,source,hashes[:duration*RATE],binaries,"soak",19700,
                     ExperimentClock(),windows,duration)
    cut_results = []
    for w in result["windows"]:
        ip, = w["cut_paths"]
        surviving = next(p for p in PATHS if p != ip)
        dropped = result["phases"][ip][w["name"]]["data_dropped"]
        survived = result["phases"][surviving][w["name"]]["data_forwarded"]
        recovered = w["first_media_after_restore_seconds"][ip]
        cut_results.append(dict(name=w["name"], dropped=dropped,surviving_forwarded=survived,
                                path_return_seconds=recovered,
                                passed=bool(dropped and survived and recovered is not None)))
    result["cut_results"] = cut_results
    result["passed"] = bool(result["registered"] and result["error"] is None and
         result["receiver_rc"] == 0 and result["frame_hashes_match"] and
         result["packet_counts"].get("rexmit_forwarded",0)>0 and
         result["unique_dropped_sequences_retransmitted_forwarded"]>0 and
         result["receiver_max_progress_gap_seconds"] is not None and
         result["receiver_max_progress_gap_seconds"]<4 and all(c["passed"] for c in cut_results))
    result["scenario"] = "thirty_minute_hd_combined_soak"
    return result


def reconnect(root,source,hashes,binaries):
    root.mkdir()
    clock = ExperimentClock()
    windows = [("both_paths_down",OUTAGE_START,OUTAGE_END,PATHS)]
    attempts = []
    # First attempt has a long sink target so blackout occurs mid-stream.
    # Subsequent fresh sessions have an 18s acceptance target. New ports and
    # one-time secret distinguish reconnect from continuing the old SRT session.
    for number in range(1,1+len(BACKOFF)+1):
        duration = 40 if number==1 else RECONNECT_FRAMES//RATE
        outcome = session(root/f"attempt-{number}",source,hashes[:duration*RATE],
                          binaries,"dual",19800+(number-1)*10,clock,windows,duration,True)
        outcome["attempt"] = number
        attempts.append(outcome)
        # A genuine post-outage receiver trajectory plus decoded exact source
        # verifies recovery, not merely a socket reopening.
        if number>1 and outcome["receiver_rc"]==0 and outcome["frame_hashes_match"]:
            break
        if number<=len(BACKOFF):
            outcome["backoff_seconds"] = BACKOFF[number-1]
            time.sleep(BACKOFF[number-1])
    first = attempts[0]
    final = attempts[-1]
    drops = sum(a["phases"][p]["both_paths_down"]["data_dropped"]
                for a in attempts for p in PATHS)
    first_progress = final["first_progress_at_fault_clock_seconds"]
    resumed = first_progress-OUTAGE_END if first_progress is not None else None
    # First session must have sent and seen progress, then the two-link
    # blackout must be injected, then a new exact session completes.
    passed = (len(attempts)>1 and first["receiver_progress_updates"]>1 and
              not first["frame_hashes_match"] and drops>0 and
              final["frame_hashes_match"] and final["receiver_rc"]==0 and
              final["registered"] and final["error"] is None and
              resumed is not None and resumed>=0 and resumed<=45)
    return dict(scenario="total_outage_supervised_reconnect",passed=bool(passed),
             fault_interval_seconds=[OUTAGE_START,OUTAGE_END],watchdog_seconds=WATCHDOG_SECONDS,
             restart_backoffs_seconds=list(BACKOFF),new_session_count=len(attempts),
             intentionally_dropped_data=drops,
             restore_to_first_receiver_progress_seconds=round(resumed,3) if resumed is not None else None,
             first_session_preserved_all_frames=first["frame_hashes_match"],attempts=attempts)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--srtla-dir", required=True)
    parser.add_argument("--output", default="srtla-soak-summary.json")
    parser.add_argument("--soak-seconds", type=int, default=SOAK_SECONDS)
    args = parser.parse_args()
    if args.soak_seconds != 1800:
        raise SystemExit("This broadcast qualification requires exactly 1800 seconds")
    binaries = pathlib.Path(args.srtla_dir).resolve()
    upstream = sp.run(["git","-C",str(binaries),"rev-parse","HEAD"],capture_output=True,text=True,check=True).stdout.strip()
    if upstream != UPSTREAM:
        raise SystemExit("unexpected SRTLA commit")
    links = sp.run(["ip","-j","link","show"],capture_output=True,text=True,check=True)
    if [r["ifname"] for r in json.loads(links.stdout)] != ["lo"]:
        raise SystemExit("run inside isolated loopback-only network namespace")
    result = dict(scope="actual SRTLA binaries, isolated loopback impairments and process supervisor; not WAN/production qualification",
                  upstream=upstream,latency_ms=LATENCY_MS,
                  ffmpeg=sp.run(["ffmpeg","-version"],capture_output=True,text=True,check=True).stdout.splitlines()[0],
                  soak_seconds=args.soak_seconds,width=1920,height=1080,fps=25,codec="H.264",target_codec_bitrate_bps=4000000,hash_comparison="decoded frame hashes, relative PTS, duration",checks=[])
    with tempfile.TemporaryDirectory(prefix="fredo-soak-") as td:
        temp = pathlib.Path(td)
        source = temp/"source.ts"
        sp.run(["ffmpeg","-nostdin","-v","error","-y","-f","lavfi","-i","testsrc2=size=1920x1080:rate=25",
                "-t",str(args.soak_seconds+20),"-an","-c:v","libx264","-threads","4",
                "-preset","ultrafast","-g","25","-keyint_min","25","-sc_threshold","0","-bf","0",
                "-b:v","4M","-minrate","4M","-maxrate","4M","-bufsize","8M",
                "-x264-params","nal-hrd=cbr:force-cfr=1","-f","mpegts",str(source)],
                check=True,timeout=1500)
        print("HD source encoded; verifying source frame timestamps and hashes",flush=True)
        result["source_bytes"] = source.stat().st_size
        result["source_transport_mean_bps"] = round(source.stat().st_size*8/(args.soak_seconds+20))
        hashes = framehash(source)
        if len(hashes) != (args.soak_seconds+20)*RATE:
            raise RuntimeError("synthetic source failed frame control")
        print("Source verified:",len(hashes),"frames; commencing real-time transfer",flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            fs = [pool.submit(soak,temp/"soak",source,hashes,binaries,args.soak_seconds),
                  pool.submit(reconnect,temp/"reconnect",source,hashes,binaries)]
            for f in concurrent.futures.as_completed(fs):
                res = f.result()
                result["checks"].append(res)
                print(res["scenario"], "PASS" if res["passed"] else "FAIL", flush=True)
    result["passed"] = all(x["passed"] for x in result["checks"])
    payload=json.dumps(result,indent=2)
    pathlib.Path(args.output).write_text(payload+"\n")
    print(payload,flush=True)
    return 0 if result["passed"] else 1


if __name__=="__main__":
    raise SystemExit(main())
