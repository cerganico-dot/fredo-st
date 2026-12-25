#!/usr/bin/env python3
"""Delayed contribution lab, not real-time SDI or SRTLA transport.

Loopback TCP is the replaceable, deliberately rate-limited transport. A test
blackout rejects all connections. SQLite journals survive worker reconstruction.
Only authenticated/encrypted transport is appropriate outside this test.
"""
from __future__ import annotations
import argparse, concurrent.futures, hashlib, json, pathlib, socket, socketserver
import sqlite3, statistics, struct, subprocess, tempfile, threading, time

FPS, TIMESCALE, SEG = 25, 90000, 1.0
MAX_PAYLOAD = 16 * 1024 * 1024

def sha(data): return hashlib.sha256(data).hexdigest()

def recvn(sock, n):
    b = bytearray()
    while len(b) < n:
        chunk = sock.recv(n-len(b))
        if not chunk: raise ConnectionError("connection closed")
        b.extend(chunk)
    return bytes(b)

def put_json(sock, value):
    b = json.dumps(value, separators=(",",":")).encode()
    sock.sendall(struct.pack("!I",len(b))+b)

def get_json(sock):
    n = struct.unpack("!I",recvn(sock,4))[0]
    if n > 8192: raise ValueError("header too large")
    return json.loads(recvn(sock,n))

class CapacityError(RuntimeError): pass

class Journal:
    def __init__(self, path, max_bytes, receive=False):
        self.path, self.cap, self.receive = str(path), max_bytes, receive
        with self.connect() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("CREATE TABLE IF NOT EXISTS media (seq INTEGER PRIMARY KEY, pts INTEGER NOT NULL, duration INTEGER NOT NULL, hash TEXT NOT NULL, body BLOB NOT NULL, arrival REAL NOT NULL)")
            c.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, val INTEGER NOT NULL)")
            c.execute("INSERT OR IGNORE INTO state VALUES ('next',0)")
    def connect(self):
        c = sqlite3.connect(self.path,timeout=5)
        c.execute("PRAGMA synchronous=FULL")
        return c
    def put(self, seq, pts, duration, digest, data, arrival):
        if sha(data)!=digest or duration!=TIMESCALE or pts<0: raise ValueError("integrity/PTS")
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            existing = c.execute("SELECT pts,duration,hash FROM media WHERE seq=?",(seq,)).fetchone()
            if existing:
                if existing!=(pts,duration,digest): raise ValueError("conflicting duplicate")
                return False
            nxt = c.execute("SELECT val FROM state WHERE key='next'").fetchone()[0]
            if seq!=nxt: raise ValueError(f"sequence gap: expected {nxt}, got {seq}")
            if self.receive and seq>0:
                prior = c.execute("SELECT pts,duration FROM media WHERE seq=?",(seq-1,)).fetchone()
                if not prior or pts!=prior[0]+prior[1]: raise ValueError("PTS discontinuity")
            used = c.execute("SELECT COALESCE(SUM(length(body)),0) FROM media").fetchone()[0]
            if used+len(data)>self.cap: raise CapacityError("retention limit: do not evict unacknowledged media")
            c.execute("INSERT INTO media VALUES (?,?,?,?,?,?)",(seq,pts,duration,digest,data,arrival))
            c.execute("UPDATE state SET val=? WHERE key='next'",(seq+1,))
        return True
    def next_pending(self):
        with self.connect() as c:
            return c.execute("SELECT seq,pts,duration,hash,body,arrival FROM media ORDER BY seq LIMIT 1").fetchone()
    def get(self, seq):
        with self.connect() as c:
            return c.execute("SELECT seq,pts,duration,hash,body,arrival FROM media WHERE seq=?",(seq,)).fetchone()
    def acknowledge(self, seq, digest):
        # exact ACK only; ACK is sent AFTER receiver's SQLite transaction commits.
        with self.connect() as c:
            row=c.execute("SELECT hash FROM media WHERE seq=?",(seq,)).fetchone()
            if not row or row[0]!=digest: raise ValueError("bad acknowledgement; retain segment")
            c.execute("DELETE FROM media WHERE seq=?",(seq,))
    def usage(self):
        with self.connect() as c:
            return c.execute("SELECT count(*),COALESCE(sum(length(body)),0) FROM media").fetchone()

def run_cmd(args):
    p=subprocess.run(args,capture_output=True,text=True)
    if p.returncode: raise RuntimeError(f'{args[0]} exit {p.returncode}: {p.stderr[-2000:]}')
    return p.stdout

def generate(root,n):
    # Encode one continuous MPEG-TS first. Cut at actual video keyframe
    # packet boundaries, without re-muxing: preserve every continuity counter,
    # PAT/PMT, PCR and original timestamp byte when reassembled in order.
    joined=root/"source.ts"
    run_cmd(["ffmpeg","-hide_banner","-loglevel","error","-y","-f","lavfi","-i","testsrc2=size=1920x1080:rate=25","-t",str(n),"-an","-c:v","libx264","-threads","4","-preset","ultrafast","-g","25","-keyint_min","25","-sc_threshold","0","-bf","0","-pix_fmt","yuv420p","-b:v","4M","-minrate","4M","-maxrate","4M","-bufsize","8M","-x264-params","nal-hrd=cbr:force-cfr=1","-f","mpegts",str(joined)])
    packets=json.loads(run_cmd(["ffprobe","-v","error","-select_streams","v:0","-show_packets","-show_entries","packet=pts,pos,flags","-of","json",str(joined)]))["packets"]
    pts=[p["pts"] for p in packets]
    assert len(pts)==n*FPS and all(b-a==TIMESCALE//FPS for a,b in zip(pts,pts[1:])), "source timestamp discontinuity"
    raw=joined.read_bytes()
    assert len(raw)%188==0
    offsets=[0]
    for k in range(FPS,len(packets),FPS):
        p=packets[k]
        pos=int(p["pos"])
        assert "K" in p["flags"] and pos%188==0 and raw[pos]==0x47 and pos>offsets[-1],"expected MPEG-TS keyframe packet boundary"
        offsets.append(pos)
    offsets.append(len(raw))
    parts=[raw[a:b] for a,b in zip(offsets,offsets[1:])]
    assert len(parts)==n and sum(map(len,parts))==len(raw)
    del raw
    out=root/"ref.md5"
    run_cmd(["ffmpeg","-hide_banner","-v","error","-xerror","-y","-copyts","-i",str(joined),"-map","0:v:0","-fps_mode","passthrough","-f","framemd5",str(out)])
    return parts, pts[0], hash_lines(out)

def hash_lines(path):
    return [line.strip() for line in path.read_text().splitlines() if not line.startswith("#") and line.strip()]

def exercise(root,parts,first_pts,delay,outage,rate_factor,cap_bytes,ref):
    root.mkdir()
    src_path,rx_path=root/"sender.sqlite",root/"receiver.sqlite"
    sender=Journal(src_path,cap_bytes)
    # Receiver retains all segments for this bounded lab. Production must retire
    # played segments according to a retention policy, not remove unseen media.
    receiver=Journal(rx_path,sum(map(len,parts))+1024,True)
    n=len(parts); mean_bytes=sum(map(len,parts))/n
    lock=threading.Lock(); stop=threading.Event()
    stats={"connect_failures":0,"attempts":0,"duplicates":0,"acked":0,"peak_spool_bytes":0,"peak_spool_segments":0,"receiver_new":0,"outage_rejections":0,"ack_deliberately_lost":0,"alarms":[],"arrivals":{},"playout":[]}
    dropped_ack=False
    start=time.monotonic()+.5
    elapsed=lambda:time.monotonic()-start
    def in_blackout():
        return outage is not None and outage[0]<=elapsed()<outage[1]
    def alarm(msg):
        with lock: stats["alarms"].append(msg)
    def sleep_until(t):
        while not stop.is_set():
            d=t-elapsed()
            if d<=0: return True
            stop.wait(min(.05,d))
        return False
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            nonlocal dropped_ack
            self.request.settimeout(2)
            try:
                if in_blackout():
                    with lock: stats["outage_rejections"]+=1
                    return
                h=get_json(self.request)
                if not isinstance(h.get("size"),int) or not 0<h["size"]<=MAX_PAYLOAD: raise ValueError("payload size")
                data=recvn(self.request,h["size"])
                if in_blackout():
                    with lock: stats["outage_rejections"]+=1
                    return
                # Open journal per connection; no volatile receive offset.
                arrival=elapsed()
                fresh=Journal(rx_path,receiver.cap,True).put(h["seq"],h["pts"],h["duration"],h["sha256"],data,arrival)
                with lock:
                    if fresh:
                        stats["receiver_new"]+=1
                        stats["arrivals"][h["seq"]]=arrival
                    else: stats["duplicates"]+=1
                    # Lose ACK after durable commit, intentionally; sender must retry.
                    if outage and h["seq"]==outage[0]+1 and not dropped_ack:
                        dropped_ack=True
                        stats["ack_deliberately_lost"]+=1
                        return
                put_json(self.request,{"seq":h["seq"],"sha256":h["sha256"],"status":"ok"})
            except (OSError,ValueError,KeyError,TypeError,CapacityError) as exc:
                alarm("receiver rejected segment: "+str(exc))
    class Server(socketserver.TCPServer):
        allow_reuse_address=True
    serv=Server(("127.0.0.1",0),Handler)
    server_thread=threading.Thread(target=serv.serve_forever,daemon=True)
    server_thread.start()
    def capture():
        try:
            for seq,data in enumerate(parts):
                # Pre-generated reference is released at actual live capture rate.
                if not sleep_until(seq+SEG): return
                sender.put(seq,first_pts+seq*TIMESCALE,TIMESCALE,sha(data),data,elapsed())
                count,used=sender.usage()
                with lock:
                    stats["peak_spool_bytes"]=max(stats["peak_spool_bytes"],used)
                    stats["peak_spool_segments"]=max(stats["peak_spool_segments"],count)
        except CapacityError as exc:
            alarm(str(exc));stop.set()
        except Exception as exc:
            alarm("capture failure: "+str(exc));stop.set()
    def transmit():
        reopened=False
        try:
            while not stop.is_set():
                # Explicit restart/reconstruction of sender journal during outage.
                if outage and not reopened and elapsed()>outage[0]+4:
                    pending_j=Journal(src_path,cap_bytes)
                    with lock: stats["restart_pending"]=pending_j.usage()[0]
                    reopened=True
                row=Journal(src_path,cap_bytes).next_pending()
                if row is None:
                    if elapsed()>n+1: return
                    stop.wait(.03);continue
                seq,pts,dur,digest,data,_=row
                if stop.wait(len(data)/(mean_bytes*rate_factor)): return
                with lock: stats["attempts"]+=1
                try:
                    with socket.create_connection(serv.server_address,timeout=1) as conn:
                        conn.settimeout(2)
                        put_json(conn,{"seq":seq,"pts":pts,"duration":dur,"sha256":digest,"size":len(data)})
                        conn.sendall(data)
                        ack=get_json(conn)
                    if ack!={"seq":seq,"sha256":digest,"status":"ok"}: raise ValueError("bad ACK")
                    Journal(src_path,cap_bytes).acknowledge(seq,digest)
                    with lock:stats["acked"]+=1
                except (OSError,ConnectionError,ValueError):
                    with lock:stats["connect_failures"]+=1
                    stop.wait(.04)
        except Exception as exc:
            alarm("sender failure: "+str(exc));stop.set()
    out=root/"rx.md5"; raw=root/"played.ts"
    play_errors=[]
    def play():
        proc=None
        try:
            # At each exact scheduled segment boundary, release only media
            # already received and hash-verified. Missing segment raises alarm:
            # never silently slide the clock or duplicate a frame to fill gap.
            with raw.open("wb") as output, (root/"decode.log").open("wb") as err:
                proc=subprocess.Popen(["ffmpeg","-hide_banner","-v","error","-xerror","-y","-copyts","-f","mpegts","-i","pipe:0","-map","0:v:0","-fps_mode","passthrough","-f","framemd5",str(out)],stdin=subprocess.PIPE,stderr=err)
                for seq in range(n):
                    deadline=seq+delay
                    if not sleep_until(deadline): break
                    row=receiver.get(seq)
                    release=elapsed()
                    if row is None or row[5]>deadline+.05 or release>deadline+.25:
                        alarm(f"PLAYOUT_GAP seq={seq} deadline={deadline:.3f} actual={release:.3f}")
                        stop.set();break
                    data=row[4]
                    if sha(data)!=row[3]:raise ValueError("receiver spool corrupted")
                    output.write(data)
                    proc.stdin.write(data);proc.stdin.flush()
                    with lock:stats["playout"].append({"seq":seq,"deadline":deadline,"released":release,"arrived":row[5]})
                proc.stdin.close()
                rc=proc.wait(timeout=20)
                if rc and not stats["alarms"]:
                    play_errors.append("decoder exit "+str(rc))
        except Exception as exc:
            play_errors.append(str(exc));stop.set()
        finally:
            if proc is not None and proc.poll() is None:
                proc.kill();proc.wait()
    threads=[threading.Thread(target=target,daemon=True) for target in (capture,transmit,play)]
    for thread in threads:thread.start()
    horizon=time.monotonic()+n+delay+30
    for t in threads:t.join(max(0,horizon-time.monotonic()))
    stop.set()
    for t in threads:t.join(5)
    serv.shutdown();serv.server_close();server_thread.join(2)
    if any(t.is_alive() for t in threads):alarm("worker timeout")
    stats["alarms"]+=play_errors
    timing=stats.pop("playout"); arrivals=stats.pop("arrivals")
    lines=hash_lines(out) if out.exists() else []
    source_hashes=ref[:n*FPS]
    stats["released_segments"]=len(timing)
    stats["source_frames"]=n*FPS
    stats["decoded_frames"]=len(lines)
    stats["exact_frame_hash_and_pts"]=lines==source_hashes and len(lines)==n*FPS
    expected_digest=hashlib.sha256()
    for part in parts:
        expected_digest.update(part)
    actual_digest=hashlib.sha256()
    if raw.exists():
        with raw.open("rb") as f:
            for block in iter(lambda:f.read(1024*1024),b""):
                actual_digest.update(block)
    stats["exact_encoded_bytes"]=raw.exists() and raw.stat().st_size==sum(map(len,parts)) and actual_digest.digest()==expected_digest.digest()
    stats["sender_remaining_segments"]=sender.usage()[0]
    stats["receiver_durable_segments"]=receiver.usage()[0]
    stats["min_playout_margin_s"]=round(min((x["deadline"]-x["arrived"] for x in timing),default=0),3)
    stats["max_playout_release_late_s"]=round(max((x["released"]-x["deadline"] for x in timing),default=0),3)
    stats["observed_min_delay_s"]=round(max((v-k for k,v in arrivals.items()),default=0),3)
    stats["rate_cap_bytes_s"]=round(mean_bytes*rate_factor)
    stats["source_mean_bytes_s"]=round(mean_bytes)
    stats["delay_s"]=delay;stats["outage_s"]=outage
    if outage:
        resume=[v for v in arrivals.values() if v>=outage[1]]
        stats["first_commit_after_recovery_s"]=round(min(resume)-outage[1],3) if resume else None
        old=[v for k,v in arrivals.items() if k+1<=outage[1] and k+1>=outage[0]]
        stats["last_outage_segment_delivered_s"]=round(max(old)-outage[1],3) if old else None
    stats["elapsed_s"]=round(elapsed(),3)
    return stats

def unit_checks(root):
    d=root/"unit.sqlite"; j=Journal(d,4)
    j.put(0,0,TIMESCALE,sha(b"12"),b"12",0)
    try:j.acknowledge(0,"wrong")
    except ValueError:pass
    else:raise AssertionError("wrong ACK accepted")
    assert j.usage()==(1,2)
    j2=Journal(d,4);assert j2.get(0)[4]==b"12"
    try:j2.put(1,TIMESCALE,TIMESCALE,sha(b"345"),b"345",0)
    except CapacityError:pass
    else:raise AssertionError("unacked segment evicted")
    assert j2.usage()==(1,2)
    j2.acknowledge(0,sha(b"12"));assert j2.usage()==(0,0)
    j2.put(1,TIMESCALE,TIMESCALE,sha(b"34"),b"34",0)
    rx=Journal(root/"unit-rx.sqlite",16,True)
    assert rx.put(0,0,TIMESCALE,sha(b"ab"),b"ab",0)
    assert not rx.put(0,0,TIMESCALE,sha(b"ab"),b"ab",1)
    try:rx.put(0,0,TIMESCALE,sha(b"zz"),b"zz",1)
    except ValueError:pass
    else:raise AssertionError("conflicting duplicate accepted")
    try:rx.put(2,2*TIMESCALE,TIMESCALE,sha(b"cd"),b"cd",2)
    except ValueError:pass
    else:raise AssertionError("sequence gap accepted")
    return {"wrong_ack_retained":True,"restart_pending_retained":True,"cap_alarm_no_eviction":True,"duplicate_idempotent":True,"conflicting_duplicate_rejected":True,"sequence_gap_rejected":True}

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--output",default="lossless-summary.json");ap.add_argument("--duration",type=int,default=1800)
    args=ap.parse_args()
    assert args.duration==1800, "broadcast qualification requires exactly 30 real minutes"
    with tempfile.TemporaryDirectory(prefix="fredo-spool-") as tmp:
        root=pathlib.Path(tmp)
        units=unit_checks(root)
        print("Encoding 30-minute HD source",flush=True)
        parts,first_pts,ref=generate(root,args.duration)
        assert len(ref)==args.duration*FPS
        print("HD reference verified:",len(ref),"frames; starting timed capture and playout",flush=True)
        cap=max(map(len,parts))*45
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            good=pool.submit(exercise,root/"positive",parts,first_pts,36,(900,925),4.0,cap,ref)
            bad=pool.submit(exercise,root/"negative",parts[:12],first_pts,2.5,None,.35,cap,ref)
            neg,positive=bad.result(),good.result()
        positive_ok=(not positive["alarms"] and positive["exact_frame_hash_and_pts"] and positive["exact_encoded_bytes"] and positive["released_segments"]==len(parts) and positive["acked"]==len(parts) and positive["sender_remaining_segments"]==0 and positive["outage_rejections"]>0 and positive["duplicates"]>=1 and positive["ack_deliberately_lost"]==1 and positive.get("restart_pending",0)>0)
        negative_ok=any("PLAYOUT_GAP" in msg for msg in neg["alarms"]) and not neg["exact_frame_hash_and_pts"]
        report={"transport":"loopback TCP application transport (not SRT/SRTLA); all connections rejected during outage","source":"silent 1920x1080 25 fps H.264 target 4 Mbps, pre-generated then released at capture cadence for 1800 seconds","units":units,"positive":positive,"negative_capacity":neg,"checks":{"total_blackout_no_frame_loss":positive_ok,"insufficient_capacity_raises_gap":negative_ok},"passed":positive_ok and negative_ok}
        pathlib.Path(args.output).write_text(json.dumps(report,indent=2)+"\n")
        print(json.dumps(report,indent=2))
        return 0 if report["passed"] else 1
if __name__=="__main__":raise SystemExit(main())
