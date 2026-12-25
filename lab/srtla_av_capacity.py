#!/usr/bin/env python3
"""End-to-end protected contribution over encrypted SRT Live Message API + real SRTLA.
Separate from low-latency SRT Live mode; loopback-only lab, never production.
"""
from __future__ import annotations
import argparse, array, concurrent.futures, ctypes, hashlib, json, pathlib
import secrets, struct, subprocess as sp, tempfile, threading, time
from lossless_spool import Journal, CapacityError, sha, put_json, get_json, recvn, TIMESCALE, MAX_PAYLOAD, unit_checks
from srtla_resilience import UPSTREAM, PATHS, ready, stop, data_packet
from srtla_soak import ExperimentClock, MeasuredRelay

class Wire:
    def __init__(self, so):
        self.lib=ctypes.CDLL(str(so))
        for n in ("listen","dial"):
            f=getattr(self.lib,"fredo_"+n);f.argtypes=[ctypes.c_int,ctypes.c_char_p];f.restype=ctypes.c_int
        for n in ("accept","close","state"):
            f=getattr(self.lib,"fredo_"+n);f.argtypes=[ctypes.c_int];f.restype=ctypes.c_int
        for n in ("send","recv"):
            f=getattr(self.lib,"fredo_"+n);f.argtypes=[ctypes.c_int,ctypes.c_void_p,ctypes.c_int];f.restype=ctypes.c_int
        self.lib.fredo_error.restype=ctypes.c_char_p
        assert self.lib.fredo_init()==0
    def err(self):return self.lib.fredo_error().decode(errors="replace")[:160]
    def sock(self,fd):
        if fd<0:raise OSError(self.err())
        return SSocket(self,fd)
    def listen(self,p,key):return self.sock(self.lib.fredo_listen(p,key))
    def dial(self,p,key):return self.sock(self.lib.fredo_dial(p,key))

class SSocket:
    def __init__(self,wire,fd):self.wire,self.fd=wire,fd;self.lock=threading.Lock();self.rbuf=b'';self.sseq=self.rseq=0;self.rate=None;self.next_send=0.;self.pace_bytes=0;self.cancel=None
    def close(self):
        with self.lock:
            if self.fd>=0:
                fd=self.fd;self.fd=-1;self.wire.lib.fredo_close(fd)
    def accept(self):return self.wire.sock(self.wire.lib.fredo_accept(self.fd))
    def sendall(self,data):
        while data:
            payload=data[:1312]
            msg=struct.pack("!I",self.sseq)+payload
            # Pace application messages in groups of 8 packets, not 1MiB bursts.
            if self.rate:
                if self.cancel and self.cancel():raise ConnectionError("pacing cancelled")
                now=time.monotonic()
                if now>self.next_send+.015:self.next_send=now
                self.next_send+=len(payload)/self.rate
                self.pace_bytes+=len(payload)
                if self.pace_bytes>=8*1312:
                    time.sleep(max(0,self.next_send-time.monotonic()))
                    self.pace_bytes=0
            n=self.wire.lib.fredo_send(self.fd,msg,len(msg))
            if n!=len(msg):raise OSError(self.wire.err())
            self.sseq=(self.sseq+1)&0xffffffff
            data=data[len(payload):]
    def recv(self,n):
        if not self.rbuf:
            buf=ctypes.create_string_buffer(1316)
            got=self.wire.lib.fredo_recv(self.fd,buf,len(buf))
            if got<4:raise OSError(self.wire.err())
            observed=struct.unpack("!I",buf.raw[:4])[0]
            if observed!=self.rseq:raise OSError("live message gap: replay unacknowledged chunks")
            self.rseq=(self.rseq+1)&0xffffffff
            self.rbuf=buf.raw[4:got]
        out,self.rbuf=self.rbuf[:n],self.rbuf[n:]
        return out

class AVRelay(MeasuredRelay):
    def __init__(self,*args,**kwargs):
        cap=kwargs.pop("cap")
        super().__init__(*args,**kwargs);self.reverse_application_packets=0
        self.cap=cap;self.tokens=cap*.10;self.last_token=time.monotonic()
        self.cap_drops=0;self.eligible_bytes=0;self.accepted_bytes=0;self.burst_bytes=cap*.10
    def enqueue(self,payload,source,outbound,now):
        if not outbound and data_packet(payload):self.reverse_application_packets+=1
        # Aggregate media datagram policer across BOTH links; control bypasses.
        if outbound and data_packet(payload):
            _,cut=self.phase(self.clock.elapsed(now))
            if source[0] not in cut:
                self.tokens=min(self.burst_bytes,self.tokens+max(0,now-self.last_token)*self.cap)
                self.last_token=now
                size=len(payload)+28
                self.eligible_bytes+=size
                if size>self.tokens:
                    self.cap_drops+=1
                    return
                self.tokens-=size;self.accepted_bytes+=size
        super().enqueue(payload,source,outbound,now)
    def summary(self):
        result=super().summary()
        result.update({"aggregate_media_wire_cap_Bps":round(self.cap),"policer_drops":self.cap_drops,
                       "eligible_wire_bytes":self.eligible_bytes,"policer_admitted_wire_bytes":self.accepted_bytes,
                       "token_bucket_burst_bytes":round(self.burst_bytes)})
        return result

def run(args,binary=False):
    p=sp.run(args,capture_output=True,check=False)
    if p.returncode:raise RuntimeError(f"{args[0]} exited {p.returncode}: "+p.stderr.decode(errors="replace")[-2000:])
    return p.stdout if binary else p.stdout.decode()

def packet_info(path):
    packets=json.loads(run(["ffprobe","-v","error","-show_packets","-show_entries","packet=stream_index,pts,dts,duration,pos,flags","-of","json",str(path)]))["packets"]
    streams=json.loads(run(["ffprobe","-v","error","-show_streams","-show_entries","stream=index,codec_type,time_base,sample_rate","-of","json",str(path)]))["streams"]
    return packets,{s["codec_type"]:s for s in streams}

def decode_cmd(input,out):
    return ["ffmpeg","-nostdin","-v","error","-xerror","-y","-copyts","-i",input,"-map","0:v:0","-map","0:a:0","-fps_mode:v","passthrough","-c:a","pcm_s16le","-f","framemd5",str(out)]
def md5_by_stream(path):
    rows={}
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):continue
        chunks=[x.strip() for x in line.split(",")]
        rows.setdefault(chunks[0],[]).append(chunks)
    return rows

def marker_measure(path, duration, fps):
    packets,streams=packet_info(path)
    v=[p for p in packets if p["stream_index"]==streams["video"]["index"]]
    a=[p for p in packets if p["stream_index"]==streams["audio"]["index"]]
    assert streams["video"]["time_base"]==streams["audio"]["time_base"]=="1/90000"
    assert all(q["pts"]-p["pts"]==TIMESCALE//fps for p,q in zip(v,v[1:]))
    assert all(q["pts"]-p["pts"]==1920 for p,q in zip(a,a[1:]))
    pixels=run(["ffmpeg","-v","error","-xerror","-i",str(path),"-map","0:v:0","-vf","crop=16:16:8:8,format=gray","-fps_mode","passthrough","-f","rawvideo","-"],True)
    pcm=run(["ffmpeg","-v","error","-xerror","-i",str(path),"-map","0:a:0","-ac","1","-ar","48000","-f","s16le","-"],True)
    samples=array.array("h");samples.frombytes(pcm)
    if __import__("sys").byteorder!="little":samples.byteswap()
    vm=[];am=[];last=False
    for i in range(len(pixels)//256):
        bright=sum(pixels[i*256:(i+1)*256])/256>210
        if bright and not last:vm.append(v[0]["pts"]/TIMESCALE+i/fps)
        last=bright
    # Pulse onset from 5-ms energy/peak blocks; pair nearest events, dropping
    # startup/end for encoder priming. Independent from packet equality.
    last=-1.0
    for i in range(0,len(samples)-239,240):
        if max(abs(x) for x in samples[i:i+240])>6000:
            t=a[0]["pts"]/TIMESCALE+i/48000
            if t-last>.25:am.append(t)
            last=t
    pairs=[]
    for t in vm[1:-1]:
        if am:pairs.append(min(abs(t-u) for u in am))
    return {"video_frames":len(v),"audio_packets":len(a),"pcm_samples":len(samples),
            "pcm_sha256":sha(pcm),"video_first_pts":v[0]["pts"],"audio_first_pts":a[0]["pts"],
            "video_last_pts":v[-1]["pts"],"audio_last_pts":a[-1]["pts"],
            "visual_marker_count":len(vm),"audio_marker_count":len(am),
            "paired_interior_markers":len(pairs),
            "max_av_marker_offset_ms":round(max(pairs,default=999)*1000,3),
            "marker_pass":len(vm)>=duration-1 and len(am)>=duration-1 and len(pairs)>=duration-3 and max(pairs,default=999)<.065}

def generate(root,n,width,height,fps,bitrate):
    p=root/"ref.ts"
    vf="drawbox=x=0:y=0:w=48:h=48:color=black:t=fill,drawbox=x=0:y=0:w=48:h=48:color=white:t=fill:enable='lt(mod(t,1),0.039)'"
    af="aevalsrc=if(lt(mod(t\\,1)\\,0.04)\\,0.7*sin(2*PI*1000*t)\\,0):s=48000"
    run(["ffmpeg","-nostdin","-v","error","-y","-f","lavfi","-i",f"testsrc2=size={width}x{height}:rate={fps}",
          "-f","lavfi","-i",af,"-t",str(n),"-vf",vf,"-c:v","libx264","-threads","2","-preset","ultrafast","-g",str(fps),
          "-keyint_min",str(fps),"-sc_threshold","0","-bf","0","-pix_fmt","yuv420p","-b:v",bitrate,"-maxrate",bitrate,
          "-bufsize",bitrate,"-c:a","aac","-b:a","128k","-ac","1","-ar","48000","-f","mpegts",str(p)])
    packets,streams=packet_info(p)
    vp=[x for x in packets if x["stream_index"]==streams["video"]["index"]]
    assert len(vp)==n*fps
    offsets=[0]+[int(vp[k]["pos"]) for k in range(fps,len(vp),fps)]+[p.stat().st_size]
    assert all(b>a and a%188==0 for a,b in zip(offsets,offsets[1:]))
    assert all("K" in vp[k]["flags"] for k in range(0,len(vp),fps))
    # Store chunk locations, not entire source in RAM. A-V interleaving and all
    # MPEG-TS bytes remain exactly intact on concatenation.
    info=[(offsets[i],offsets[i+1]-offsets[i]) for i in range(n)]
    ref=root/"ref.md5";run(decode_cmd(str(p),ref))
    marker=marker_measure(p,n,fps)
    assert marker["marker_pass"],marker
    assert len(md5_by_stream(ref)["0"])==n*fps
    return p,info,vp[0]["pts"],ref,marker

class Session:
    def __init__(self,root,wire,binaries,clock,windows,base,receiver,on_ack,stats,lock,wire_cap):
        self.root,self.wire,self.binaries,self.clock,self.windows,self.base=root,wire,binaries,clock,windows,base
        self.receiver,self.on_ack,self.stats,self.lock=receiver,on_ack,stats,lock
        root.mkdir()
        self.relay=AVRelay(base+1,base+2,"soak",clock,windows,cap=wire_cap)
        self.key=secrets.token_hex(20).encode()
        self.listen=self.client=self.server=None
        self.tx=self.rx=self.thread=self.ack_thread=None
        self.pending={};self.pending_lock=threading.Lock();self.failed=threading.Event();self.last_sent=-1
        self.logs=[];self.reason=None;self.registered=False
        self.stopping=False
    def start(self):
        self.relay.start()
        try:
            self.listen=self.wire.listen(self.base+3,self.key)
            ips=self.root/"path.txt";ips.write_text("\n".join(PATHS)+"\n")
            self.logs=[(self.root/n).open("w") for n in ("r.log","s.log")]
            self.rx=sp.Popen([str(self.binaries/"srtla_rec"),str(self.base+2),"127.0.0.1",str(self.base+3)],stdout=self.logs[0],stderr=self.logs[0])
            if not ready(self.rx,self.base+2):raise OSError("receiver group not bound")
            self.tx=sp.Popen([str(self.binaries/"srtla_send"),str(self.base),"127.0.0.1",str(self.base+1),str(ips)],stdout=self.logs[1],stderr=self.logs[1])
            if not ready(self.tx,self.base):raise OSError("sender group not bound")
            self.registered=self.relay.wait_registered(seconds=6)
            if not self.registered:raise OSError("registration unavailable")
            self.thread=threading.Thread(target=self.receive,daemon=True);self.thread.start()
            self.client=self.wire.dial(self.base,self.key)
            return True
        except (OSError,RuntimeError) as exc:self.reason=str(exc)[:100];return False
    def receive(self):
        try:
            self.server=self.listen.accept()
            while not self.stopping:
                h=get_json(self.server)
                if not isinstance(h.get("size"),int) or not 0<h["size"]<=MAX_PAYLOAD:raise ValueError("invalid size")
                data=recvn(self.server,h["size"])
                arrival=self.clock.elapsed(time.monotonic())
                fresh=self.receiver.put(h["seq"],h["pts"],h["duration"],h["sha256"],data,arrival)
                with self.lock:
                    if fresh:
                        self.stats["receiver_new"]+=1
                        self.stats["arrivals"][h["seq"]]=arrival
                    else:self.stats["duplicates"]+=1
                if self.on_ack(h["seq"]):
                    self.server.close();return
                put_json(self.server,{"seq":h["seq"],"sha256":h["sha256"],"status":"ok"})
        except (OSError,ConnectionError):pass
        except (KeyError,ValueError,CapacityError) as exc:
            if not self.stopping:
                with self.lock:self.stats["alarms"].append("protocol rejected: "+str(exc))
        finally:
            if self.server:self.server.close()
    def pending_count(self):
        with self.pending_lock:return len(self.pending)
    def start_ack_reader(self,sender):
        def read_acks():
            try:
                while not self.stopping:
                    if not self.pending_count():
                        time.sleep(.01);continue
                    ack=get_json(self.client)
                    with self.pending_lock:
                        seq=min(self.pending);digest=self.pending[seq]
                        if ack!={"seq":seq,"sha256":digest,"status":"ok"}:raise ValueError("bad ACK")
                        # Remove from sender only after verified durable receiver ACK.
                        sender.acknowledge(seq,digest)
                        del self.pending[seq]
                    with self.lock:self.stats["sender_acked"]+=1
            except (OSError,ConnectionError,ValueError) as exc:
                if not self.stopping:
                    self.reason="ack failed: "+type(exc).__name__
                    self.failed.set()
        self.ack_thread=threading.Thread(target=read_acks,daemon=True);self.ack_thread.start()
    def put(self,row):
        seq,pts,dur,digest,data,_=row
        with self.pending_lock:
            self.pending[seq]=digest;self.last_sent=seq
        put_json(self.client,{"seq":seq,"pts":pts,"duration":dur,"sha256":digest,"size":len(data)})
        self.client.sendall(data)
    def close(self):
        self.stopping=True
        for s in (self.client,self.server,self.listen):
            if s:s.close()
        stop(self.tx);stop(self.rx)
        if self.thread:self.thread.join(5)
        if self.ack_thread:self.ack_thread.join(5)
        self.relay.stop_event.set();self.relay.join(3)
        for f in self.logs:f.close()
        out=self.relay.summary()
        out.update({"registered":self.registered,"reverse_application_packets":self.relay.reverse_application_packets,"session_error":self.reason})
        return out

def case(root,wire,binaries,source,info,pts,ref,refmarker,delay,outage,rate,base,drop_ack,fps,short_negative=False,wire_factor=2.0,retained_seconds=80):
    root.mkdir()
    sender=Journal(root/"send.db",max(size for _,size in info)*retained_seconds)
    receiver=Journal(root/"receive.db",sum(size for _,size in info)+1024,True)
    stop_all=threading.Event();lock=threading.Lock()
    stats={"sender_acked":0,"receiver_new":0,"duplicates":0,"ack_lost":0,"alarms":[],"arrivals":{},"playout":[],"sessions":[],"peak_segments":0,"peak_pending_bytes":0}
    clock=ExperimentClock();clock.zero=time.monotonic()+.5
    elapsed=lambda:clock.elapsed(time.monotonic())
    windows=[("both_paths_down",outage[0],outage[1],PATHS),("single_path_down",42,48,(PATHS[0],))]
    n=len(info);mean_bytes=sum(size for _,size in info)/n
    def alarm(x):
        with lock:stats["alarms"].append(x)
    def wait(t):
        while not stop_all.is_set():
            d=t-elapsed()
            if d<=0:return True
            stop_all.wait(min(.025,d))
        return False
    def on_ack(seq):
        with lock:
            if drop_ack and seq==outage[0]+1 and stats["ack_lost"]==0:
                stats["ack_lost"]+=1
                return True
        return False
    def capture():
        try:
            with source.open("rb") as f:
                for seq,(at,size) in enumerate(info):
                    if not wait(seq+1):return
                    f.seek(at);data=f.read(size)
                    assert len(data)==size
                    sender.put(seq,pts+seq*TIMESCALE,TIMESCALE,sha(data),data,elapsed())
                    count,used=sender.usage()
                    with lock:
                        stats["peak_segments"]=max(stats["peak_segments"],count)
                        stats["peak_pending_bytes"]=max(stats["peak_pending_bytes"],used)
        except CapacityError as exc:
            alarm(f"CAPTURE_RETENTION_GAP seq={seq}: {exc}");stop_all.set()
        except Exception as exc:alarm("capture: "+str(exc));stop_all.set()
    def transmit():
        session=None;attempt=0
        try:
            while not stop_all.is_set():
                if session and session.failed.is_set():
                    stats["sessions"].append(session.close());session=None
                    stop_all.wait(.25);continue
                if session and session.pending_count()>=12:
                    stop_all.wait(.025);continue
                with sender.connect() as c:
                    row=c.execute("SELECT seq,pts,duration,hash,body,arrival FROM media WHERE seq>? ORDER BY seq LIMIT 1",(session.last_sent if session else -1,)).fetchone()
                if row is None:
                    if elapsed()>n+1 and sender.usage()[0]==0:return
                    stop_all.wait(.03);continue
                if not session:
                    attempt+=1
                    if attempt>30:raise RuntimeError("reconnect limit")
                    session=Session(root/f"session{attempt}",wire,binaries,clock,windows,base+attempt*8,receiver,on_ack,stats,lock,mean_bytes*wire_factor)
                    if not session.start():
                        stats["sessions"].append(session.close());session=None
                        stop_all.wait(.25);continue
                    session.client.rate=mean_bytes*rate
                    session.client.cancel=lambda: stop_all.is_set() or session.failed.is_set()
                    session.start_ack_reader(sender)
                if stop_all.is_set():return
                if session.failed.is_set():continue
                try:
                    session.put(row)
                except (OSError,ValueError,ConnectionError):
                    stats["sessions"].append(session.close());session=None
                    stop_all.wait(.25)
        except Exception as exc:alarm("sender: "+str(exc));stop_all.set()
        finally:
            if session:stats["sessions"].append(session.close())
    out=root/"received.ts";outmd5=root/"rx.md5"
    def playout():
        proc=None
        try:
            with out.open("wb") as file,(root/"decoder.log").open("wb") as err:
                # Decoder receives data on the fixed schedule, not after test.
                proc=sp.Popen(decode_cmd("pipe:0",outmd5),stdin=sp.PIPE,stderr=err)
                for seq in range(n):
                    deadline=seq+delay
                    if not wait(deadline):break
                    row=receiver.get(seq);release=elapsed()
                    if row is None or row[5]>deadline+.05 or release>deadline+.25:
                        alarm(f"PLAYOUT_GAP seq={seq} deadline={deadline:.3f} actual={release:.3f}")
                        stop_all.set();break
                    file.write(row[4]);proc.stdin.write(row[4]);proc.stdin.flush()
                    with lock:stats["playout"].append((seq,deadline,release,row[5]))
                proc.stdin.close()
                if proc.wait(timeout=20)!=0 and not stats["alarms"]:alarm("decoder rejected stream")
        except Exception as exc:alarm("playout: "+str(exc));stop_all.set()
        finally:
            if proc and proc.poll() is None:proc.kill();proc.wait()
    threads=[threading.Thread(target=fn,daemon=True) for fn in (capture,transmit,playout)]
    for t in threads:t.start()
    deadline=time.monotonic()+n+delay+35
    for t in threads:t.join(max(0,deadline-time.monotonic()))
    stop_all.set()
    for t in threads:t.join(10)
    if any(t.is_alive() for t in threads):alarm("worker still running")
    timings=stats.pop("playout");arrivals=stats.pop("arrivals")
    refrows=md5_by_stream(ref);rows=md5_by_stream(outmd5) if outmd5.exists() else {}
    def digestfile(p):
        h=hashlib.sha256()
        with p.open("rb") as f:
            while data:=f.read(1024*1024):h.update(data)
        return h.hexdigest()
    complete=out.exists() and out.stat().st_size==sum(size for _,size in info)
    byte_exact=complete and digestfile(out)==digestfile(source)
    stats.update({
        "pacing_mode":"8-message groups","source_seconds":n,"playout_delay_s":delay,"blackout_s":list(outage),"rate_cap_bytes_s":round(mean_bytes*rate),
        "source_mean_bytes_s":round(mean_bytes),"remaining_unacked":sender.usage()[0],
        "released_segments":len(timings),"max_release_late_s":round(max((x[2]-x[1] for x in timings),default=0),3),
        "min_release_margin_s":round(min((x[1]-x[3] for x in timings),default=0),3),
        "encoded_byte_exact":byte_exact,"decoded_video_frames":len(rows.get("0",[])),"decoded_audio_frames":len(rows.get("1",[])),
        "frame_hash_and_pts_exact":rows==refrows and byte_exact,"elapsed_s":round(elapsed(),3),
        "last_outage_chunk_after_restore_s":round(max((v for k,v in arrivals.items() if outage[0]<=k+1<=outage[1]),default=outage[1])-outage[1],3),
        "first_arrival_after_restore_s":round(min((v for v in arrivals.values() if v>=outage[1]),default=outage[1])-outage[1],3),
    })
    stats["catchup_after_restore_s"]=next((round(v-outage[1],3) for k,v in sorted(arrivals.items()) if k+1>=outage[1] and v-(k+1)<=2.5),None)
    stats["max_arrival_lag_s"]=round(max((v-(k+1) for k,v in arrivals.items()),default=0),3)
    stats["last_arrival_lag_s"]=round(arrivals[max(arrivals)]-(max(arrivals)+1),3) if arrivals else None
    stats["last_10_max_arrival_lag_s"]=round(max((arrivals[k]-(k+1) for k in sorted(arrivals)[-10:]),default=0),3)
    stats["remaining_unacked_bytes"]=sender.usage()[1]
    stats["retention_cap_bytes"]=sender.cap
    stats["wire_cap_bytes_s"]=round(mean_bytes*wire_factor)
    stats["policer_drops"]=sum(s["policer_drops"] for s in stats["sessions"])
    stats["source_sha256"]=digestfile(source)
    stats["received_sha256"]=digestfile(out) if out.exists() else None
    stats["outage_media_datagrams_dropped"]=sum(s["phases"][p]["both_paths_down"]["data_dropped"] for s in stats["sessions"] for p in PATHS)
    stats["forward_media_by_path"]={p:sum(s["phases"][p][phase]["data_forwarded"] for s in stats["sessions"] for phase in s["phases"][p]) for p in PATHS}
    stats["reverse_application_packets"]=sum(s["reverse_application_packets"] for s in stats["sessions"])
    if not short_negative and byte_exact:
        stats["received_av"]=marker_measure(out,n,fps)
        stats["av_exact"]=stats["received_av"]==refmarker
    else:stats["av_exact"]=False
    return stats

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--srtla-dir",required=True);ap.add_argument("--shim",required=True)
    ap.add_argument("--output",default="srtla-av-summary.json");ap.add_argument("--duration",type=int,default=65)
    ap.add_argument("--hd",action="store_true");args=ap.parse_args()
    assert 55<=args.duration<=1800
    if args.hd and args.duration>120:raise SystemExit("long HD requires streaming marker/QC and disk-retirement qualification")
    fps=50 if args.hd else 25;w,h,br=(1920,1080,"8M") if args.hd else (320,180,"500k")
    binaries=pathlib.Path(args.srtla_dir).resolve()
    assert run(["git","-C",str(binaries),"rev-parse","HEAD"]).strip()==UPSTREAM
    assert [x["ifname"] for x in json.loads(run(["ip","-j","link","show"]))]==["lo"]
    wire=Wire(pathlib.Path(args.shim).resolve())
    try:
        with tempfile.TemporaryDirectory(prefix="fredo-av-integration-") as td:
            root=pathlib.Path(td);source,info,pts,ref,marker=generate(root,args.duration,w,h,fps,br)
            # D chosen before capture; never alter during play to disguise gaps.
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                good=pool.submit(case,root/"positive",wire,binaries,source,info,pts,ref,marker,35,(12,31),1.65,21000,True,fps,False,2.0,80)
                bad=pool.submit(case,root/"negative",wire,binaries,source,info,pts,ref,marker,20,(12,31),0.55,22000,False,fps,True,.7,80)
                full=pool.submit(case,root/"overflow",wire,binaries,source,info,pts,ref,marker,50,(12,31),0.55,23000,False,fps,True,.7,8)
                neg,overflow,positive=bad.result(),full.result(),good.result()
            ok=(not positive["alarms"] and positive["encoded_byte_exact"] and positive["frame_hash_and_pts_exact"]
                and positive["av_exact"] and positive["sender_acked"]==args.duration and positive["remaining_unacked"]==0
                and positive["outage_media_datagrams_dropped"]>0 and positive["ack_lost"]==1 and positive["duplicates"]>=1
                and positive["reverse_application_packets"]>0 and all(v>0 for v in positive["forward_media_by_path"].values())
                and positive["min_release_margin_s"]>=5 and positive["catchup_after_restore_s"] is not None
                and positive["last_arrival_lag_s"]<=2.5)
            nok=any("PLAYOUT_GAP" in x for x in neg["alarms"]) and neg["released_segments"]>0 and not neg["encoded_byte_exact"]
            ook=(any("CAPTURE_RETENTION_GAP" in x for x in overflow["alarms"]) and overflow["remaining_unacked"]>0
                 and 0<overflow["remaining_unacked_bytes"]<=overflow["retention_cap_bytes"] and not overflow["encoded_byte_exact"])
            report={"scope":"encrypted SRT Live Message + real SRTLA; aggregate IPv4 UDP outbound data token-bucket policer, application pacing, deterministic loss/jitter; synthetic loopback only",
                "upstream":UPSTREAM,"fps":fps,"resolution":[w,h],"source_av":marker,"positive":positive,"negative":neg,"overflow":overflow,
                "checks":{"protected_av_continuity":bool(ok),"insufficient_capacity_alarm":bool(nok),"retention_overflow_alarm":bool(ook)},"passed":bool(ok and nok and ook)}
            pathlib.Path(args.output).write_text(json.dumps(report,indent=2)+"\n");print(json.dumps(report,indent=2),flush=True)
            return 0 if report["passed"] else 1
    finally:wire.lib.fredo_cleanup()
if __name__=="__main__":raise SystemExit(main())
