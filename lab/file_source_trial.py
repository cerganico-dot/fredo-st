#!/usr/bin/env python3
"""Bounded file-source contribution trial. Linux native implementation.
Normalizes an authorized local clip, paces it at 1s media cadence, uses
encrypted protected messages over actual SRTLA. Never captures desktop/SDI.
Not production deployment. No public listener without an operator firewall.
"""
import argparse, hashlib, ipaddress, json, os, pathlib, secrets, shutil
import subprocess as sp, threading, time
from lossless_spool import Journal, CapacityError, sha, put_json, get_json, recvn, TIMESCALE
from srtla_av_capacity import Wire, Session, packet_info, decode_cmd, md5_by_stream, run
from srtla_resilience import UPSTREAM, ready, stop

def filehash(p):
    h=hashlib.sha256()
    with pathlib.Path(p).open("rb") as f:
        while b:=f.read(1048576):h.update(b)
    return h.hexdigest()

def dump(p,obj):
    p.write_text(json.dumps(obj,indent=2)+"\n")
def check_bins(a):
    p=pathlib.Path(a.srtla_dir).resolve()
    assert run(["git","-C",str(p),"rev-parse","HEAD"]).strip()==UPSTREAM
    assert all((p/x).is_file() for x in ("srtla_send","srtla_rec"))
    key=os.environ.get("FREDO_TRIAL_KEY","").encode()
    if not 24<=len(key)<=79:raise ValueError("Set FREDO_TRIAL_KEY locally (24–79 bytes); do not share in chat or command arguments")
    return p,key,Wire(pathlib.Path(a.shim).resolve())
def work(p):
    p=pathlib.Path(p).resolve()
    p.mkdir(mode=0o700,parents=True,exist_ok=False)
    return p

def qc(p,root):
    md5=root/"qc.md5";run(decode_cmd(str(p),md5))
    rows=md5_by_stream(md5)
    # Frame MD5 includes stream index, DTS, PTS, duration and size.
    records={k:{"count":len(v),"sha256":sha(json.dumps(v,separators=(",",":")).encode())} for k,v in rows.items()}
    # decode_cmd maps video then stereo PCM_s16le from the normalized TS.
    if "1" in rows:
        records["1"]["pcm_samples_per_channel"]=sum(int(row[4]) for row in rows["1"])//4
    packets,streams=packet_info(p)
    for k,v in streams.items():
        subset=[z["pts"] for z in packets if z["stream_index"]==v["index"]]
        records["packet_"+k]={"count":len(subset),"first_pts":subset[0],"last_pts":subset[-1],"pts_sha256":sha(json.dumps(subset).encode())}
    return {"ts_sha256":filehash(p),"streams":records}

def prepare(a):
    root=work(a.work);src=pathlib.Path(a.input).resolve()
    if not src.is_file():raise ValueError("Input must be an authorized local video file")
    if not 10<=a.seconds<=120:raise ValueError("initial trial 10–120 seconds")
    streams=json.loads(run(["ffprobe","-v","error","-show_streams","-show_entries","stream=codec_type","-of","json",str(src)]))["streams"]
    if not any(s["codec_type"]=="video" for s in streams):raise ValueError("source contains no video")
    audio=any(s["codec_type"]=="audio" for s in streams)
    out=root/"reference.ts"
    f=["ffmpeg","-nostdin","-v","error","-y","-i",str(src)]
    if not audio:f+=["-f","lavfi","-i","anullsrc=r=48000:cl=stereo"]
    f+=["-map","0:v:0","-map","0:a:0" if audio else "1:a:0","-t",str(a.seconds),
        "-vf","fps=50,scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1",
        "-c:v","libx264","-preset","ultrafast","-threads","2","-pix_fmt","yuv420p","-g","50","-keyint_min","50","-sc_threshold","0","-bf","0",
        "-b:v","8M","-maxrate","8M","-bufsize","8M","-c:a","aac","-b:a","160k","-ar","48000","-ac","2","-af","apad",
        "-f","mpegts",str(out)]
    run(f)
    packets,streams=packet_info(out);v=[p for p in packets if p["stream_index"]==streams["video"]["index"]]
    if len(v)!=a.seconds*50:raise ValueError("Input shorter than requested test duration (choose shorter trial)")
    assert all(q["pts"]-p["pts"]==1800 for p,q in zip(v,v[1:]))
    starts=[0]+[int(v[i]["pos"]) for i in range(50,len(v),50)]+[out.stat().st_size]
    assert all(b>a and a%188==0 for a,b in zip(starts,starts[1:]))
    parts=[]
    with out.open("rb") as f:
        for i,(at,end) in enumerate(zip(starts,starts[1:])):
            f.seek(at);data=f.read(end-at)
            assert data[0]==0x47 and "K" in v[i*50]["flags"]
            parts.append({"seq":i,"pts":v[0]["pts"]+i*TIMESCALE,"duration":TIMESCALE,"offset":at,"size":len(data),"sha256":sha(data)})
    manifest={"format":"fredo-file-trial-v1","trial_id":secrets.token_hex(16),"seconds":a.seconds,"source_audio":audio,"segments":parts,"reference_qc":qc(out,root)}
    dump(root/"manifest.json",manifest)
    print(json.dumps({"prepared":True,"duration":a.seconds,"frames":len(v),"reference":str(out),"manifest":str(root/"manifest.json"),"note":"compare normalized TS, not original source bits"}))
    return 0

def get_manifest(a):
    m=json.loads(pathlib.Path(a.manifest).read_text())
    assert m["format"]=="fredo-file-trial-v1" and 10<=m["seconds"]<=120 and len(m["segments"])==m["seconds"]
    assert all(p["seq"]==i and 0<p["size"]<=16*1024*1024 and p["duration"]==TIMESCALE for i,p in enumerate(m["segments"]))
    if a.start<time.time()-2:raise ValueError("common Unix start must be in future")
    if not 5<=a.delay<=120:raise ValueError("delay must be 5–120 seconds")
    return m,time.monotonic()+a.start-time.time()

def routes(a,root):
    host=str(ipaddress.IPv4Address(a.remote))
    addresses=[str(ipaddress.IPv4Address(x)) for x in a.path]
    assert 1<=len(addresses)<=2 and len(set(addresses))==len(addresses)
    mappings=[]
    for address in addresses:
        p=json.loads(run(["ip","-j","route","get",host,"from",address]))[0]
        mappings.append({"path":address,"device":p["dev"],"gateway":p.get("gateway")})
    if len(addresses)==2 and len({x["device"] for x in mappings})!=2 and not a.loopback_ci:
        raise ValueError("two source addresses select the same interface; configure policy routing first")
    if a.loopback_ci and not all(ipaddress.IPv4Address(x).is_loopback for x in addresses+[host]):
        raise ValueError("loopback-ci only with loopback endpoints")
    (root/"paths.txt").write_text("\n".join(addresses)+"\n")
    dump(root/"routes.json",mappings)
    return host,mappings

class Client:
    # Same tested verified ACK and pending window as integrated capacity gate.
    start_ack_reader=Session.start_ack_reader
    put=Session.put
    pending_count=Session.pending_count
    def __init__(self,wire,process,client,stats,lock,event,rate):
        self.wire,self.process,self.client,self.stats,self.lock=wire,process,client,stats,lock
        self.pending={};self.pending_lock=threading.Lock();self.last_sent=-1
        self.failed=threading.Event();self.stopping=False;self.reason=None;self.ack_thread=None
        client.rate=rate;client.cancel=lambda:event.is_set() or self.failed.is_set()
    def close(self):
        self.stopping=True;self.client.close();stop(self.process)
        if self.ack_thread:self.ack_thread.join(5)

def send(a):
    m,zero=get_manifest(a);root=work(a.work);b,key,wire=check_bins(a);host,mappings=routes(a,root)
    ref=pathlib.Path(a.reference).resolve()
    if filehash(ref)!=m["reference_qc"]["ts_sha256"]:raise ValueError("reference hash differs from manifest")
    total=sum(p["size"] for p in m["segments"]);rate=total/m["seconds"]*a.rate
    if not .25<=a.rate<=5:raise ValueError("rate bound .25–5x source")
    sender=Journal(root/"pending.sqlite",a.retention_mib*1024*1024)
    event=threading.Event();lock=threading.Lock();stats={"sender_acked":0,"alarms":[],"peak_bytes":0,"connect_attempts":0}
    def alarm(msg):stats["alarms"].append(msg);event.set()
    def capture():
        try:
            with ref.open("rb") as f:
                for p in m["segments"]:
                    if event.wait(max(0,zero+p["seq"]+1-time.monotonic())):return
                    f.seek(p["offset"]);data=f.read(p["size"])
                    sender.put(p["seq"],p["pts"],p["duration"],p["sha256"],data,time.monotonic()-zero)
                    stats["peak_bytes"]=max(stats["peak_bytes"],sender.usage()[1])
        except CapacityError as exc:alarm(f"CAPTURE_RETENTION_GAP seq={p['seq']}: {exc}")
        except Exception as exc:alarm("capture: "+str(exc))
    th=threading.Thread(target=capture,daemon=True);th.start()
    session=None
    try:
        until=zero+m["seconds"]+a.delay
        while not event.is_set() and time.monotonic()<until:
            if session and session.failed.is_set():session.close();session=None
            if session and session.pending_count()>=12:event.wait(.02);continue
            with sender.connect() as c:row=c.execute("SELECT seq,pts,duration,hash,body,arrival FROM media WHERE seq>? ORDER BY seq LIMIT 1",(session.last_sent if session else -1,)).fetchone()
            if not row:
                if stats["sender_acked"]==m["seconds"]:break
                event.wait(.03);continue
            if session is None:
                stats["connect_attempts"]+=1
                if stats["connect_attempts"]>30:alarm("RECONNECT_LIMIT");break
                with (root/"srtla.log").open("ab") as log:
                    proc=sp.Popen([str(b/"srtla_send"),str(a.local_port),host,str(a.remote_port),str(root/"paths.txt")],stdout=log,stderr=log)
                try:
                    if not ready(proc,a.local_port):raise OSError("local sender not bound")
                    client=wire.dial(a.local_port,key)
                    session=Client(wire,proc,client,stats,lock,event,rate);session.start_ack_reader(sender)
                except OSError:stop(proc);event.wait(.5);continue
            try:session.put(row)
            except (OSError,ValueError,ConnectionError):session.close();session=None;event.wait(.25)
        if stats["sender_acked"]!=m["seconds"] and not stats["alarms"]:alarm("DELIVERY_DEADLINE")
    finally:
        event.set()
        if session:session.close()
        th.join(5);wire.lib.fredo_cleanup()
    stats.update({"pending_segments":sender.usage()[0],"pending_bytes":sender.usage()[1],"passed":stats["sender_acked"]==m["seconds"] and not stats["alarms"],"trial_id":m["trial_id"]})
    dump(root/"sender-summary.json",stats);print(json.dumps(stats));return 0 if stats["passed"] else 1

def receive(a):
    m,zero=get_manifest(a);root=work(a.work);b,key,wire=check_bins(a)
    receiver=Journal(root/"receive.sqlite",sum(p["size"] for p in m["segments"])+1024,True)
    events={"alarms":[],"new":0,"duplicates":0,"arrival_lag":[],"release_margin":[],"release_late":[]};halt=threading.Event()
    listen=wire.listen(a.local_port,key);client=[None]
    with (root/"srtla.log").open("wb") as log:
        proc=sp.Popen([str(b/"srtla_rec"),str(a.listen_port),"127.0.0.1",str(a.local_port)],stdout=log,stderr=log)
    if not ready(proc,a.listen_port):stop(proc);listen.close();raise RuntimeError("SRTLA receiver UDP not bound")
    def receive_loop():
        while not halt.is_set():
            try:
                client[0]=listen.accept()
                while not halt.is_set():
                    header=get_json(client[0]);seq=header.get("seq")
                    if type(seq)!=int or not 0<=seq<m["seconds"]:raise ValueError("invalid seq")
                    p=m["segments"][seq]
                    if header!={k:p[k] for k in ("seq","pts","duration","sha256","size")}:raise ValueError("manifest mismatch")
                    data=recvn(client[0],p["size"])
                    arrival=time.monotonic()-zero
                    if receiver.put(seq,p["pts"],p["duration"],p["sha256"],data,arrival):
                        events["new"]+=1;events["arrival_lag"].append(arrival-seq-1)
                    else:events["duplicates"]+=1
                    put_json(client[0],{"seq":seq,"sha256":p["sha256"],"status":"ok"})
            except (OSError,ConnectionError):pass
            except (ValueError,CapacityError,KeyError) as exc:
                events["alarms"].append("PROTOCOL_REJECTED: "+str(exc));halt.set()
            finally:
                if client[0]:client[0].close();client[0]=None
    t=threading.Thread(target=receive_loop,daemon=True);t.start()
    print("Receiver ready; common start epoch:",a.start,flush=True)
    out=root/"received.ts";released=0
    try:
        with out.open("wb") as f:
            for seq in range(m["seconds"]):
                deadline=zero+seq+a.delay
                if halt.wait(max(0,deadline-time.monotonic())):break
                row=receiver.get(seq);now=time.monotonic()
                if not row or row[5]>seq+a.delay+.05 or now>deadline+.25:
                    events["alarms"].append(f"PLAYOUT_GAP seq={seq} late_s={now-deadline:.3f}");break
                f.write(row[4]);f.flush();released+=1
                events["release_margin"].append(round(seq+a.delay-row[5],3))
                events["release_late"].append(round(now-deadline,3))
    finally:
        halt.set()
        if client[0]:client[0].close()
        listen.close();stop(proc);t.join(5);wire.lib.fredo_cleanup()
    actual=qc(out,root) if released==m["seconds"] else None
    exact=actual==m["reference_qc"] and not events["alarms"]
    margin=min(events["release_margin"],default=0)
    final_lag=events["arrival_lag"][-1] if events["arrival_lag"] else None
    admission=exact and margin>=5 and final_lag is not None and final_lag<=2.5
    if exact and not admission:events["alarms"].append("CAPACITY_ADMISSION_FAILED: file exact, deadline margin or final arrival lag below gate")
    events.update({"released":released,"trial_id":m["trial_id"],"received_qc":actual,
                   "exact":actual==m["reference_qc"],"continuity_passed":exact,
                   "min_release_margin_s":margin,"last_arrival_lag_s":final_lag,
                   "max_release_late_s":max(events["release_late"],default=0),
                   "passed":bool(admission)})
    dump(root/"receiver-summary.json",events);print(json.dumps({k:v for k,v in events.items() if k not in ("arrival_lag","release_margin","release_late")}));return 0 if events["passed"] else 1

def main():
    ap=argparse.ArgumentParser();sub=ap.add_subparsers(dest="command",required=True)
    p=sub.add_parser("prepare");p.add_argument("--input",required=True);p.add_argument("--work",required=True);p.add_argument("--seconds",type=int,default=30)
    for cmd in ("send","receive"):
        p=sub.add_parser(cmd)
        for k in ("work","manifest","srtla-dir","shim"):p.add_argument("--"+k,required=True)
        p.add_argument("--local-port",type=int,required=True);p.add_argument("--start",type=float,required=True);p.add_argument("--delay",type=float,default=35)
        if cmd=="send":
            p.add_argument("--reference",required=True);p.add_argument("--remote",required=True);p.add_argument("--remote-port",type=int,default=5000)
            p.add_argument("--path",action="append",required=True);p.add_argument("--rate",type=float,default=1.65);p.add_argument("--retention-mib",type=int,default=128)
            p.add_argument("--loopback-ci",action="store_true")
        else:p.add_argument("--listen-port",type=int,default=5000)
    a=ap.parse_args();return {"prepare":prepare,"send":send,"receive":receive}[a.command](a)
if __name__=="__main__":raise SystemExit(main())
