"""Test real distro libRIST CLI in duplicated vs weighted multipath mode.

Synthetic silent MPEG-TS only, loopback-only network namespace, two emulated
routes. Actual received TS bytes, strict decoded-frame hashes, UDP payload
bandwidth and matched datagram delays. No raw datagrams, secrets or logs leave
the temporary directory. Native RIST ARQ metrics extracted when emitted.
"""
import argparse, collections, concurrent.futures, hashlib, heapq, json, pathlib
import random, re, secrets, selectors, socket, statistics, subprocess as sp
import tempfile, threading, time

DURATION=1800
RATE=25
CHUNK=1316
BUFFER_MS=3000
CUTS=tuple((DURATION*f,DURATION*f+(12.0 if i%3==0 else 8.0),i%2)
           for i,f in enumerate((.08,.15,.22,.29,.36,.43,.50,.57,.64,.71,.78,.85)))

def sha(data):
    return hashlib.sha256(data).digest()

def stop(p):
    if p is None:
        return
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=5)
        except sp.TimeoutExpired:
            p.kill()
            p.wait()

def ensure_loopback():
    out=sp.run(["ip","-j","link","show"],text=True,capture_output=True,check=True)
    if [r["ifname"] for r in json.loads(out.stdout)] != ["lo"]:
        raise SystemExit("loopback only namespace required")

def framehash(path,strict=True):
    p=sp.run(["ffmpeg","-nostdin","-v","error"]+(["-xerror"] if strict else [])+["-i",str(path),
              "-map","0:v:0","-f","framemd5","-"],capture_output=True,text=True,timeout=1500)
    if p.returncode:
        return [],False
    rows=[x.split(",") for x in p.stdout.splitlines() if x and not x.startswith("#") and "," in x]
    first=int(rows[0][2]) if rows else 0
    return [(int(x[2])-first,int(x[3]),x[-1].strip()) for x in rows],True

class Clock:
    start=None
    def at(self, now):
        return None if self.start is None else now-self.start

class Route(threading.Thread):
    def __init__(self, idx, listen, destination, clock, seed):
        super().__init__(daemon=True)
        self.idx=idx
        self.clock=clock
        self.delay=(0.025,0.035)[idx]
        self.media_serial=0
        self.rng=random.Random(seed+idx)
        self.s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.s.bind(("127.0.0.1",listen))
        self.s.setblocking(False)
        self.r=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.r.bind(("127.0.0.1",0))
        self.r.connect(("127.0.0.1",destination))
        self.r.setblocking(False)
        self.sel=selectors.DefaultSelector()
        self.sel.register(self.s,selectors.EVENT_READ,True)
        self.sel.register(self.r,selectors.EVENT_READ,False)
        self.src=None
        self.done=threading.Event()
        self.count=collections.Counter()
        self.heap=[]
        self.n=0
        self.resumed={}
        self.error=None

    def phase(self,t):
        if t is None: return "setup",False
        for k,(a,b,p) in enumerate(CUTS):
            if a<=t<b:
                return f"cut{k+1}", p==self.idx
        return "normal",False

    def queue(self,payload,outbound,now):
        t=self.clock.at(now)
        phase,cut=self.phase(t)
        # Main-profile encrypted large datagram is a wire-size class only;
        # actual native libRIST stats provide ARQ when available.
        large=len(payload)>=1000
        direction="out" if outbound else "return"
        self.count[(phase,direction,"bytes_offered")]+=len(payload)
        self.count[(phase,direction,"packets_offered")]+=1
        if large:
            self.count[(phase,direction,"large_offered")]+=1
        # Drop independent seeded 5% of large sender datagrams; all UDP in
        # both directions during a cut, including control and keepalives.
        if t is not None and outbound and large:
            self.media_serial+=1
        loss=t is not None and outbound and large and (self.rng.random()<.05 or self.media_serial%500 in (1,2,3))
        if cut or loss:
            self.count[(phase,direction,"bytes_dropped")]+=len(payload)
            self.count[(phase,direction,"packets_dropped")]+=1
            if large: self.count[(phase,direction,"large_dropped")]+=1
            return
        jitter=((self.n%7)*0.001) if t is not None else 0
        self.n+=1
        heapq.heappush(self.heap,(now+self.delay+jitter,self.n,outbound,payload))

    def run(self):
        try:
            while not self.done.is_set():
                now=time.monotonic()
                while self.heap and self.heap[0][0]<=now:
                    _,_,outbound,payload=heapq.heappop(self.heap)
                    phase,cut=self.phase(self.clock.at(now))
                    direction="out" if outbound else "return"
                    large=len(payload)>=1000
                    if cut:
                        self.count[(phase,direction,"packets_dropped_inflight")]+=1
                        self.count[(phase,direction,"bytes_dropped_inflight")]+=len(payload)
                        if large: self.count[(phase,direction,"large_dropped_inflight")]+=1
                        continue
                    if outbound:
                        self.r.send(payload)
                    elif self.src is not None:
                        self.s.sendto(payload,self.src)
                    else:
                        continue
                    self.count[(phase,direction,"packets_forwarded")]+=1
                    self.count[(phase,direction,"bytes_forwarded")]+=len(payload)
                    if large:
                        self.count[(phase,direction,"large_forwarded")]+=1
                    if outbound and large and self.clock.start is not None:
                        t=self.clock.at(now)
                        for k,(a,b,p) in enumerate(CUTS):
                            if p==self.idx and t>=b:
                                self.resumed.setdefault(f"cut{k+1}",round(t-b,4))
                wait=max(0,min(.01,self.heap[0][0]-now)) if self.heap else .01
                for ev,_ in self.sel.select(wait):
                    try:
                        if ev.data:
                            pkt,src=self.s.recvfrom(65535)
                            self.src=src
                        else:
                            pkt=self.r.recv(65535)
                        self.queue(pkt,ev.data,time.monotonic())
                    except BlockingIOError:
                        pass
        except Exception as exc:
            self.error=type(exc).__name__
        finally:
            self.sel.close(); self.s.close(); self.r.close()

    def report(self):
        phases=("setup","normal",*(f"cut{k+1}" for k in range(len(CUTS))))
        return dict(route=self.idx+1, fixed_oneway_ms=self.delay*1000, error=self.error,
                    first_large_media_after_restore_s=self.resumed,
                    counts={p:{d:{k:self.count[(p,d,k)] for k in
                        ("packets_offered","bytes_offered","large_offered","packets_forwarded",
                        "bytes_forwarded","large_forwarded","packets_dropped","bytes_dropped",
                        "large_dropped","packets_dropped_inflight","bytes_dropped_inflight",
                        "large_dropped_inflight")}
                        for d in ("out","return")} for p in phases})

class TimingSamples:
    """Source uniqueness counts all hashes; delay sample one in every 17.
    No payloads stored in memory. Cross-thread exchange contains only hashes,
    clocks, and bounded sample maps; duplicate input or output excluded."""
    def __init__(self):
        self.seen=set()
        self.duplicates=set()
        self.samples={}
        self.received={}
        self.received_duplicates=set()
    def offer(self,data,index,now):
        h=sha(data)
        if h in self.seen:
            self.duplicates.add(h)
        else:
            self.seen.add(h)
            if index%17==0:
                self.samples[h]=(index,now)
    def capture(self,data,now):
        h=sha(data)
        if h in self.samples:
            if h in self.received:
                self.received_duplicates.add(h)
            else:
                self.received[h]=now
    def summary(self,total):
        valid={h:t for h,t in self.received.items() if h not in self.duplicates and
               h not in self.received_duplicates and h in self.samples}
        samples=sorted(max(0,t-self.samples[h][1]) for h,t in valid.items())
        absent=[idx for h,(idx,_) in self.samples.items()
                if h not in self.duplicates and h not in self.received]
        return samples,absent

class Capture(threading.Thread):
    def __init__(self, port, output, timing):
        super().__init__(daemon=True)
        self.sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,4*1024*1024)
        self.sock.bind(("127.0.0.1",port))
        self.sock.settimeout(.1)
        self.done=threading.Event()
        self.output=output
        self.timing=timing
        self.count=0
        self.bytes=0
        self.digest=hashlib.sha256()
        self.last=None
        self.max_gap=None
        self.error=None
    def run(self):
        try:
            with self.output.open("wb",buffering=1024*1024) as f:
                while not self.done.is_set():
                    try:
                        data=self.sock.recv(65535)
                    except TimeoutError:
                        continue
                    now=time.monotonic()
                    if self.last is not None:
                        gap=now-self.last
                        self.max_gap=gap if self.max_gap is None else max(gap,self.max_gap)
                    self.last=now
                    f.write(data)
                    self.digest.update(data)
                    self.count+=1
                    self.bytes+=len(data)
                    self.timing.capture(data,now)
        except Exception as exc:
            self.error=type(exc).__name__
        finally:
            self.sock.close()

def native_stats(path):
    # Some package versions log JSON, others plain text. Extract only named
    # numeric ARQ/drop metrics from real log lines; never output raw logs.
    hits=collections.defaultdict(list)
    allowed={"retransmitted","retransmits","retransmit","recovered","lost","missing",
             "reordered","duplicates","duplicate","retries","received","sent","bandwidth",
             "retry_bandwidth","rtt","dropped_late","retransmit_skipped"}
    decoder=json.JSONDecoder()
    def visit(value,prefix):
        if isinstance(value,dict):
            for k,v in value.items():
                if k.lower() in allowed and isinstance(v,(int,float)) and not isinstance(v,bool):
                    hits[".".join(prefix+[k])].append(float(v))
                elif isinstance(v,(list,dict)):
                    visit(v,prefix+[k])
        elif isinstance(value,list):
            for item in value:
                visit(item,prefix+["[]"])
    for line in path.read_text(errors="replace").splitlines():
        pos=line.find("{")
        if pos<0: continue
        try: obj,_=decoder.raw_decode(line[pos:])
        except (ValueError,TypeError): continue
        visit(obj,[])
    return {k:dict(samples=len(v),maximum=max(v),last=v[-1],sum_reported_values=sum(v))
            for k,v in hits.items()}

def case(folder,source,expected,weight,base):
    folder.mkdir()
    mode="duplicate" if weight==0 else "weighted"
    clock=Clock()
    routes=[Route(i,base+2+i,base+4+i,clock,seed=6809) for i in range(2)]
    for x in routes: x.start()
    timing=TimingSamples()
    out=folder/"received.ts"
    collector=Capture(base+1,out,timing); collector.start()
    key=secrets.token_hex(20)
    rx=tx=None
    srcsock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    src_size=source.stat().st_size
    assert src_size%CHUNK==0
    num_chunks=src_size//CHUNK
    source_digest=hashlib.sha256()
    sent_count=0
    sent_bytes=0
    rxlog=folder/"receiver.log"
    txlog=folder/"sender.log"
    setup_ready=False
    tx_exit=rx_exit=None
    try:
        with rxlog.open("w") as rlog,txlog.open("w") as slog:
            receiver_urls=",".join(f"rist://@127.0.0.1:{base+4+i}?buffer={BUFFER_MS}&session-timeout=1000&keepalive-interval=100" for i in range(2))
            sender_urls=",".join(f"rist://127.0.0.1:{base+2+i}?weight={weight}&buffer={BUFFER_MS}&session-timeout=1000&keepalive-interval=100" for i in range(2))
            rx=sp.Popen(["ristreceiver","-i",receiver_urls,"-o",f"udp://127.0.0.1:{base+1}",
                  "-p","1","-s",key,"-e","256","-b",str(BUFFER_MS),"-S","1000","-v","6"],
                  stdout=rlog,stderr=rlog)
            time.sleep(.4)
            tx=sp.Popen(["ristsender","-i",f"udp://@127.0.0.1:{base}",
                    "-o",sender_urls,"-p","1","-s",key,"-e","256","-b",str(BUFFER_MS),
                    "-S","1000","-v","6"],stdout=slog,stderr=slog)
            deadline=time.monotonic()+8
            while time.monotonic()<deadline and tx.poll() is None and rx.poll() is None:
                if all(r.count[("setup","return","packets_forwarded")]>0 for r in routes):
                    setup_ready=True
                    break
                time.sleep(.1)
            if tx.poll() is None and rx.poll() is None:
                time.sleep(.75)
                clock.start=time.monotonic()
                print(f"{mode}: starting 1800s real-time source",flush=True)
                progress=0
                with source.open("rb",buffering=1024*1024) as f:
                    for i in range(num_chunks):
                        chunk=f.read(CHUNK)
                        if len(chunk)!=CHUNK:
                            raise RuntimeError("source changed")
                        deadline=clock.start+i*DURATION/num_chunks
                        wait=deadline-time.monotonic()
                        if wait>0:
                            time.sleep(wait)
                        if tx.poll() is not None or rx.poll() is not None:
                            break
                        timing.offer(chunk,i,time.monotonic())
                        srcsock.sendto(chunk,("127.0.0.1",base))
                        source_digest.update(chunk)
                        sent_count+=1
                        sent_bytes+=CHUNK
                        p=min(100,int((i+1)*100/num_chunks))
                        if p>=progress+10:
                            progress=p
                            print(f"{mode}: sent {p}% in {time.monotonic()-clock.start:.1f}s",flush=True)
                time.sleep(6)
            tx_exit=tx.poll()
            rx_exit=rx.poll()
    finally:
        srcsock.close()
        stop(tx); stop(rx)
        for r in routes:
            r.done.set()
            r.join(timeout=2)
        collector.done.set();collector.join(timeout=3)
    print(f"{mode}: real-time media finished. Strict decode + PTS audit",flush=True)
    decoded,clean=framehash(out) if collector.bytes else ([],False)
    matches=clean and decoded==expected
    forgiving,forgiving_ok=(decoded,clean) if clean else framehash(out,False) if collector.bytes else ([],False)
    byte_matches=(collector.bytes==src_size and sent_count==num_chunks and
                  source_digest.digest()==collector.digest.digest())
    routes_out=[r.report() for r in routes]
    samples,absent=timing.summary(num_chunks)
    phase_names=["normal"]+[f"cut{k+1}" for k in range(len(CUTS))]
    bytes_offered=sum(r["counts"][p]["out"]["bytes_offered"]
                      for r in routes_out for p in phase_names)
    normal_bytes=[r["counts"]["normal"]["out"]["bytes_offered"] for r in routes_out]
    normal_seconds=DURATION-sum(b-a for a,b,_ in CUTS)
    normal_ratio=sum(normal_bytes)/(src_size*normal_seconds/DURATION)
    cut_checks=[]
    for k,(_,_,failed) in enumerate(CUTS):
        phase=f"cut{k+1}"
        bad_route=routes_out[failed]
        survivor=routes_out[1-failed]
        dropped=bad_route["counts"][phase]["out"]["large_dropped"]+bad_route["counts"][phase]["out"]["large_dropped_inflight"]
        still=survivor["counts"][phase]["out"]["large_forwarded"]
        resume=bad_route["first_large_media_after_restore_s"].get(phase)
        cut_checks.append(dict(cut=phase,large_dropped=dropped,survivor_large_forwarded=still,
                            returned_large_wire_datagrams_s=resume,
                            exercised=still>50 and resume is not None and dropped>0))
    native_r=native_stats(rxlog)
    native_s=native_stats(txlog)
    proved= bool(setup_ready and sent_count==num_chunks and
         tx_exit is None and rx_exit is None and matches and byte_matches and
         collector.error is None and all(r["error"] is None for r in routes_out) and
         all(c["exercised"] for c in cut_checks))
    return dict(mode=mode,weight=weight,buffer_ms=BUFFER_MS,
       setup_bidirectional_control=setup_ready,source_datagrams=num_chunks,
       sent_datagrams=sent_count,received_datagrams=collector.count,
       source_bytes=src_size,received_bytes=collector.bytes,byte_match=byte_matches,
       source_sha256=source_digest.hexdigest(),received_sha256=collector.digest.hexdigest(),
       expected_frames=len(expected),received_decodable_frames=len(decoded),
       strict_decode_clean=clean,frame_hashes_and_relative_pts_match=matches,complete_candidate_pass=proved,
       tolerant_decodable_frames=len(forgiving),tolerant_decode_exit_success=forgiving_ok,
       timing_sample_stride=17,missing_unique_sampled_datagrams=len(absent),
       missing_unique_sampled_datagram_time_samples_s=[round(i*DURATION/num_chunks,3) for i in absent[:120]],
       source_mbps=round(src_size*8/DURATION/1e6,5),
       aggregate_wire_payload_mbps=round(bytes_offered*8/DURATION/1e6,5),
       normal_wire_payload_mbps_per_route=[round(x*8/normal_seconds/1e6,5) for x in normal_bytes],
       normal_aggregate_to_source_payload_ratio=round(normal_ratio,4),
       matching_unique_udp_latency_samples=len(samples),
       udp_latency_median_seconds=round(statistics.median(samples),4) if samples else None,
       udp_latency_p95_seconds=round(samples[min(len(samples)-1,int(len(samples)*.95))],4) if samples else None,
       max_udp_packet_arrival_gap_s=round(collector.max_gap,4) if collector.max_gap is not None else None,
       sender_native_stats=native_s,receiver_native_stats=native_r,
       native_stats_semantics="JSON scope path; use last flow_cumulative_stats, sum scope's instantaneous retransmitted",
       process_alive_at_end={"sender":tx_exit is None,"receiver":rx_exit is None},
       capture_error=collector.error,cut_checks=cut_checks,routes=routes_out)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",default="rist-hd30-summary.json")
    parser.add_argument("--mode",choices=("duplicate","weighted"),required=True)
    args=parser.parse_args()
    ensure_loopback()
    version=sp.run(["dpkg-query","-W","rist-tools","librist4"],capture_output=True,text=True,check=True).stdout
    with tempfile.TemporaryDirectory(prefix="fredo-rist-hd30-") as d:
        root=pathlib.Path(d)
        path=root/"source.ts"
        print("Encoding silent 1080p25 H.264 4Mbps CBR test source (1800s)",flush=True)
        sp.run(["ffmpeg","-nostdin","-v","error","-y","-f","lavfi","-i",
                "testsrc2=size=1920x1080:rate=25","-t",str(DURATION),"-an","-pix_fmt","yuv420p",
                "-c:v","libx264","-threads","4","-preset","ultrafast","-g","25",
                "-keyint_min","25","-sc_threshold","0","-bf","0",
                "-b:v","4M","-minrate","4M","-maxrate","4M","-bufsize","8M",
                "-x264-params","nal-hrd=cbr:force-cfr=1","-muxrate","4300k","-f","mpegts",str(path)],
                check=True,timeout=1500)
        # Pad exact 7*188 datagram boundary without changing decoded content.
        size=path.stat().st_size
        assert size%188==0
        null=bytes([0x47,0x1f,0xff,0x10])+bytes([0xff])*184
        with path.open("ab") as f:
            f.write(null*((-(size//188))%7))
        print("Source encoded. Verifying strict decoded frames and relative PTS",flush=True)
        expected,ok=framehash(path)
        if not ok or len(expected)!=DURATION*RATE:
            raise RuntimeError("synthetic source did not decode fully")
        print(f"Source verified: {len(expected)} frames. Starting {args.mode} lab",flush=True)
        result=case(root/args.mode,path,expected,0 if args.mode=="duplicate" else 1,20100)
    summary=dict(scope="real libRIST main-profile AES-256 over loopback-only emulated routes; not WAN/SDI/production qualification",
        version=version,duration_seconds=DURATION,width=1920,height=1080,fps=25,codec="H.264",target_codec_bitrate_bps=4000000,
        target_transport_muxrate_bps=4300000,cut_intervals=CUTS,
        loss="independent seeded 5% large outbound datagrams plus bursts of 3 every 500 per path",
        elapsed_stream_target_seconds=1800,result=result,passed=result["complete_candidate_pass"])
    payload=json.dumps(summary,indent=2)
    pathlib.Path(args.output).write_text(payload+"\n")
    print(payload,flush=True)
    return 0 if summary["passed"] else 1

if __name__=="__main__":
    raise SystemExit(main())
