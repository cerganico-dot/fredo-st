"""Fredo ST: actual two-runner WAN attempt using mutually authenticated WG.

Only public STUN binding requests (no media) and two owned ephemeral runners.
Signal metadata is RSA-OAEP encrypted to the peer's public key; all secret
files private and temporary. SRTLA never binds in the public namespace.
An unsuccessful direct handshake is a measured blocked result, not WAN proof.
"""
import argparse,base64,hashlib,ipaddress,json,os,pathlib,re,secrets,socket,struct
import subprocess as sp,tempfile,time,threading,urllib.request,urllib.error,zipfile

UPSTREAM="37862da3d0c13b46956efd3f88877053293d97d6"
PORT=51821
NS="fredowan"
WG="fwg0"
ROLES=("send","receive")
ADDRESSES={"send":["10.203.41.1","10.203.41.2"],"receive":["10.203.41.10"]}
COOKIE=0x2112A442

def write_private(path,data):
    path.write_bytes(data)
    path.chmod(0o600)

def other(role): return "receive" if role=="send" else "send"

def call(args,check=True,timeout=30):
    # Never echo commands, stderr, public IPs, keys, or signed URLs.
    return sp.run([str(x) for x in args],capture_output=True,timeout=timeout,check=check)

def public_probe(port):
    # RFC 5389 IPv4 XOR-MAPPED-ADDRESS, bounded public STUN binding requests.
    # Socket only accepts replies matching exact server, transaction and cookie.
    try:
        server=socket.getaddrinfo("stun.cloudflare.com",3478,socket.AF_INET,socket.SOCK_DGRAM)[0][4][0]
    except OSError:
        return {"ok":False,"reason":"stun_dns_failed"}
    s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    s.settimeout(2)
    try:
        s.bind(("0.0.0.0",port))
        for server_port in (3478,3478,53):
            tx=secrets.token_bytes(12)
            req=struct.pack("!HHI12s",0x0001,0,COOKIE,tx)
            s.sendto(req,(server,server_port))
            deadline=time.monotonic()+2
            while time.monotonic()<deadline:
                s.settimeout(max(.01,deadline-time.monotonic()))
                try: data,src=s.recvfrom(2048)
                except TimeoutError: break
                if src!=(server,server_port) or len(data)<20: continue
                ty,length,magic,rxid=struct.unpack("!HHI12s",data[:20])
                if ty!=0x0101 or magic!=COOKIE or rxid!=tx or len(data)<20+length: continue
                i=20
                while i+4<=20+length:
                    attr,n=struct.unpack("!HH",data[i:i+4])
                    body=data[i+4:i+4+n]
                    if attr in (0x20,0x0001) and len(body)==8 and body[1]==1:
                        p=struct.unpack("!H",body[2:4])[0]
                        address=struct.unpack("!I",body[4:8])[0]
                        if attr==0x20:
                            p^=COOKIE>>16; address^=COOKIE
                        ip=str(ipaddress.IPv4Address(address))
                        if ipaddress.ip_address(ip).is_global and 1<=p<=65535:
                            return {"ok":True,"ip":ip,"port":p,"stun_server_port":server_port}
                    i+=4+(n+3)//4*4
        return {"ok":False,"reason":"no_valid_stun_ipv4_response"}
    except OSError:
        return {"ok":False,"reason":"stun_udp_or_bind_failed"}
    finally: s.close()

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def _download_artifact_once(name,filename,dest,timeout=75):
    """Read own current run only; authenticated API redirect is followed
    anonymously, so the GitHub token is never given to object storage."""
    token=os.environ["GH_TOKEN"]
    repository=os.environ["GITHUB_REPOSITORY"]
    run=int(os.environ["GITHUB_RUN_ID"])
    api="https://api.github.com"
    headers={"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json",
             "User-Agent":"Fredo-ST-WAN-test","X-GitHub-Api-Version":"2022-11-28"}
    opener=urllib.request.build_opener(NoRedirect)
    deadline=time.monotonic()+timeout
    artifact=None
    while time.monotonic()<deadline:
        req=urllib.request.Request(f"{api}/repos/{repository}/actions/runs/{run}/artifacts?per_page=100",headers=headers)
        try:
            with opener.open(req,timeout=8) as response:
                record=json.load(response)
            matches=[a for a in record.get("artifacts",[]) if a["name"]==name and not a.get("expired")]
            if len(matches)==1:
                artifact=matches[0];break
        except (OSError,urllib.error.URLError,ValueError):
            pass
        time.sleep(2)
    if artifact is None or artifact["size_in_bytes"]>65536:
        raise RuntimeError("artifact_not_available_or_size_invalid")
    req=urllib.request.Request(f"{api}/repos/{repository}/actions/artifacts/{artifact['id']}/zip",headers=headers)
    try:
        with opener.open(req,timeout=10) as response:
            content=response.read(65537)
    except urllib.error.HTTPError as e:
        if e.code not in (301,302,303,307,308): raise RuntimeError("artifact_api_download_failed") from None
        loc=e.headers.get("Location","")
        if not loc.startswith("https://"): raise RuntimeError("artifact_redirect_invalid")
        # No auth headers on the signed-storage URL or later redirects.
        with urllib.request.urlopen(loc,timeout=15) as response:
            content=response.read(65537)
    if len(content)>65536: raise RuntimeError("artifact_size_limit")
    import io
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        names=z.namelist()
        if names!=[filename] or z.getinfo(filename).file_size>8192:
            raise RuntimeError("unexpected_artifact_contents")
        write_private(dest,z.read(filename))

def download_artifact(name,filename,dest):
    # Artifact objects can be listed before their ZIP is accessible.
    # Retry transport/API failures only; malformed artifact stays fail closed.
    retryable={"artifact_api_download_failed","artifact_not_available_or_size_invalid"}
    for i in range(3):
        try:return _download_artifact_once(name,filename,dest)
        except RuntimeError as e:
            reason=str(e)
            if reason not in retryable:
                print("Artifact rejected:",reason if reason in {"unexpected_artifact_contents","artifact_size_limit","artifact_redirect_invalid"} else "validation_failure",flush=True)
                raise
            print("Artifact retry",i+1,reason,flush=True)
        except (OSError,urllib.error.URLError,zipfile.BadZipFile):
            print("Artifact retry",i+1,"transient_transport_or_zip",flush=True)
        time.sleep(3+i*3)
    raise RuntimeError("artifact_exchange_exhausted")

def prepare(folder,role):
    folder.mkdir(mode=0o700,exist_ok=True)
    key=call(["wg","genkey"]).stdout
    write_private(folder/"wg.key",key)
    p=sp.run(["wg","pubkey"],input=key,capture_output=True,check=True)
    write_private(folder/"wg.pub",p.stdout)
    # RSA public key is the only clear artifact. It is scoped to this run.
    call(["openssl","genpkey","-algorithm","RSA","-pkeyopt","rsa_keygen_bits:4096","-out",folder/"rsa.key"],timeout=40)
    (folder/"rsa.key").chmod(0o600)
    call(["openssl","pkey","-in",folder/"rsa.key","-pubout","-out",folder/"public.pem"])
    print("Ephemeral public key prepared",flush=True)

def envelope(folder,role):
    attempt=os.environ["GITHUB_RUN_ATTEMPT"]
    peer=other(role)
    download_artifact(f"fredo-wan-{attempt}-{peer}-pub","public.pem",folder/"peer.pem")
    obs=public_probe(PORT)
    obj={"role":role,"run":os.environ["GITHUB_RUN_ID"],"attempt":attempt,
         "stun":obs,"wg_pub":(folder/"wg.pub").read_text().strip(),
         "boot_hash":hashlib.sha256((os.environ["GITHUB_RUN_ID"]+pathlib.Path("/proc/sys/kernel/random/boot_id").read_text().strip()+socket.gethostname()).encode()).hexdigest()}
    if role=="send": obj["srt_secret"]=secrets.token_hex(20)
    write_private(folder/"endpoint.json",json.dumps(obj,separators=(",",":")).encode())
    call(["openssl","pkeyutl","-encrypt","-pubin","-inkey",folder/"peer.pem",
          "-pkeyopt","rsa_padding_mode:oaep","-pkeyopt","rsa_oaep_md:sha256",
          "-in",folder/"endpoint.json","-out",folder/"envelope.bin"])
    print("Encrypted endpoint metadata ready; STUN candidate:",obs["ok"],flush=True)

def receive_envelope(folder,role):
    peer=other(role)
    attempt=os.environ["GITHUB_RUN_ATTEMPT"]
    download_artifact(f"fredo-wan-{attempt}-{peer}-envelope","envelope.bin",folder/"peer.bin")
    call(["openssl","pkeyutl","-decrypt","-inkey",folder/"rsa.key",
          "-pkeyopt","rsa_padding_mode:oaep","-pkeyopt","rsa_oaep_md:sha256",
          "-in",folder/"peer.bin","-out",folder/"peer.json"])
    (folder/"peer.json").chmod(0o600)
    print("Peer metadata decrypted from this run",flush=True)

def control_ready(process,port):
    deadline=time.monotonic()+8
    while time.monotonic()<deadline and process.poll() is None:
        rows=call(["ss","-Huanp"]).stdout.decode(errors="replace")
        if any(f":{port} " in line and f"pid={process.pid}," in line for line in rows.splitlines()):
            return True
        time.sleep(.1)
    return False

def finish(p):
    if not p: return None
    if p.poll() is None:
        p.terminate()
        try: p.wait(timeout=4)
        except sp.TimeoutExpired: p.kill();p.wait()
    return p.returncode

def frame_summary(path,cap=None):
    if not path.exists(): return {"frames":0,"strict":False,"digest":None}
    r=call(["ffmpeg","-nostdin","-v","error","-xerror","-i",path,"-map","0:v:0","-f","framemd5","-"],
          check=False,timeout=100)
    if r.returncode: return {"frames":0,"strict":False,"digest":None}
    rows=[line.split(",") for line in r.stdout.decode().splitlines()
          if line and not line.startswith("#") and "," in line]
    if cap is not None: rows=rows[:cap]
    if not rows: return {"frames":0,"strict":True,"digest":None}
    first=int(rows[0][2])
    vals=[(int(x[2])-first,int(x[3]),x[-1].strip()) for x in rows]
    digest=hashlib.sha256(json.dumps(vals,separators=(",",":")).encode()).hexdigest()
    return {"frames":len(vals),"strict":True,"digest":digest}

# Actual WAN transport split: reused protected SRT Live/Message, Journal and
# A/V generator from the previously verified HD30 loopback qualification.
from srtla_av_continuity import Wire, generate, decode_cmd, md5_by_stream, marker_measure
from lossless_spool import Journal, sha, put_json, get_json, recvn, MAX_PAYLOAD, TIMESCALE
N=1800; FPS=50; DELAY=50; CUT=(12,31); RATE=5; BASE=20310
# Fault schedule identical to verified 30min emulated HD qualification.
WINDOWS=[("full_"+str(i+1),a,a+19,None) for i,a in enumerate((12,300,650,1050,1450))]
WINDOWS += [("single_"+str(i+1),a,a+8,i%2) for i,a in enumerate((120,475,850,1250,1680))]
WINDOWS.sort(key=lambda x:x[1])

def digestfile(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        while data:=f.read(1024*1024):h.update(data)
    return h.hexdigest()

def av_summary(path,md5,marker=None):
    rows=md5_by_stream(md5)
    return {"bytes":path.stat().st_size,"ts_sha256":digestfile(path),
            "frame_pts_sha256":hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(",",":")).encode()).hexdigest(),
            "decoded_video_frames":len(rows.get("0",[])),"decoded_audio_frames":len(rows.get("1",[])),
            "av":marker if marker is not None else marker_measure(path,N,FPS)}

def media(folder,role,binaries,secret_file,output):
    links=json.loads(call(["ip","-j","link","show"]).stdout)
    if set(x["ifname"] for x in links)!={"lo",WG}:raise RuntimeError("unsafe_namespace")
    if call(["git","-C",binaries,"rev-parse","HEAD"]).stdout.decode().strip()!=UPSTREAM:raise RuntimeError("wrong_upstream")
    key=secret_file.read_text().strip()
    if not re.fullmatch(r"[0-9a-f]{40}",key):raise RuntimeError("invalid_media_key")
    wire=Wire(pathlib.Path(os.environ.get("RUNNER_TEMP",str(folder.parent.parent)))/"fredo_srt.so")
    stats={"role":role,"alarms":[],"sessions":0,"expected_frames":N*FPS}
    import shutil
    stats["preflight_free_bytes"]=shutil.disk_usage(folder).free
    if stats["preflight_free_bytes"]<9*1024**3:
        stats["alarms"].append("insufficient_disk_9GiB")
        output.write_text(json.dumps(stats,indent=2)+"\n");wire.lib.fredo_cleanup();return
    try:
        if role=="send": send_media(folder,binaries,key.encode(),wire,stats)
        else: receive_media(folder,binaries,key.encode(),wire,stats)
    except Exception as e:
        stats["alarms"].append("endpoint:"+type(e).__name__)
    finally:
        wire.lib.fredo_cleanup()
        output.write_text(json.dumps(stats,indent=2)+"\n")

def send_media(root,binaries,key,wire,s):
    source,info,pts,ref,marker=generate(root,N,1920,1080,FPS,"8M")
    s["source"]=av_summary(source,ref,marker)
    print("Generated and decoded 1800s source; starting real-time release",flush=True)
    mean=sum(z for _,z in info)/N
    s.update(source_mean_bytes_s=round(mean),rate_cap_bytes_s=round(mean*RATE),sender_acked=0,
             peak_segments=0,peak_pending_bytes=0,connection_failures=0,clock_offset_bound_s=None,
             cut_start_s=None,cut_end_s=None,cut_egress_drops=0,cut_ingress_drops=0,
             fault_windows=[],clock_bounds_by_minute={})
    journal=Journal(root/"send.db",max(z for _,z in info)*80)
    stop=threading.Event();start=time.monotonic()+2;epoch=time.time()+2
    elapsed=lambda:time.monotonic()-start
    def wait(t):
        return not stop.wait(max(0,t-elapsed()))
    def capture():
        try:
            with source.open("rb") as f:
                for seq,(pos,size) in enumerate(info):
                    if not wait(seq+1):return
                    f.seek(pos);data=f.read(size)
                    journal.put(seq,pts+seq*TIMESCALE,TIMESCALE,sha(data),data,elapsed())
                    count,used=journal.usage()
                    s["peak_segments"]=max(s["peak_segments"],count)
                    s["peak_pending_bytes"]=max(s["peak_pending_bytes"],used)
        except Exception as e:s["alarms"].append("capture:"+type(e).__name__);stop.set()
    def drops(cmd):
        # tc JSON structure differs by iproute2 version; root qdisc and ingress
        # action each provide cumulative drops or explicitly observed packets.
        def walk(x):
            if isinstance(x,dict):return [v for k,v in x.items() if k=="drops" and isinstance(v,int)]+[z for v in x.values() for z in walk(v)]
            if isinstance(x,list):return [z for v in x for z in walk(v)]
            return []
        return max(walk(json.loads(call(cmd).stdout)),default=0)
    def fault():
        for name,begin,end,which in WINDOWS:
            item={"name":name,"planned_start_s":begin,"planned_end_s":end,"cut_path":which}
            s["fault_windows"].append(item)
            try:
                if not wait(begin):return
                call(["tc","qdisc","add","dev",WG,"clsact"])
                if which is None:
                    call(["tc","filter","add","dev",WG,"ingress","pref","1","matchall","action","drop"])
                    call(["tc","qdisc","add","dev",WG,"root","netem","loss","100%"])
                else:
                    ip=ADDRESSES["send"][which]
                    call(["tc","filter","add","dev",WG,"ingress","protocol","ip","pref","1","flower","dst_ip",ip,"action","drop"])
                    call(["tc","filter","add","dev",WG,"egress","protocol","ip","pref","1","flower","src_ip",ip,"action","drop"])
                item["start_s"]=round(elapsed(),3)
                if not wait(end):return
                item["egress_drops"]=drops(["tc","-s","-j","qdisc","show","dev",WG] if which is None else ["tc","-s","-j","filter","show","dev",WG,"egress"])
                item["ingress_drops"]=drops(["tc","-s","-j","filter","show","dev",WG,"ingress"])
            except Exception as ex:
                s["alarms"].append("fault:"+name+":"+type(ex).__name__);stop.set();return
            finally:
                if which is None:call(["tc","qdisc","del","dev",WG,"root"],check=False)
                call(["tc","qdisc","del","dev",WG,"clsact"],check=False)
                item["end_s"]=round(elapsed(),3)
    threads=[threading.Thread(target=f,daemon=True) for f in (capture,fault)]
    for t in threads:t.start()
    ips=root/"paths.txt";ips.write_text("\n".join(ADDRESSES["send"])+"\n")
    try:
        while not stop.is_set() and elapsed()<N+DELAY-3:
            if journal.usage()[0]==0:
                if elapsed()>N+1:break
                stop.wait(.025);continue
            s["sessions"]+=1
            if s["sessions"]>60:s["alarms"].append("bounded_reconnect_limit");break
            sender=client=None
            pending={};plock=threading.Lock();failed=threading.Event();done=threading.Event()
            ack_thread=None
            with (root/"sender.log").open("a") as log:
                try:
                    sender=sp.Popen([str(binaries/"srtla_send"),str(BASE),ADDRESSES["receive"][0],str(BASE+1),str(ips)],stdout=log,stderr=log)
                    if not control_ready(sender,BASE):raise OSError("sender not bound")
                    # Same bounded SRTLA registration warmup as public-WAN feasibility.
                    if stop.wait(2):break
                    client=wire.dial(BASE,key)
                    def ack_reader():
                        try:
                            while not done.is_set():
                                with plock:has=bool(pending)
                                if not has:done.wait(.01);continue
                                ack=get_json(client);now=time.time()
                                with plock:
                                    seq=min(pending);digest,send_wall=pending[seq]
                                    if ack.get("seq")!=seq or ack.get("sha256")!=digest or ack.get("status")!="ok":raise ValueError("ACK mismatch")
                                    if seq==0:
                                        # Receiver commit timestamp lies between sender send
                                        # and ACK receipt, modulo inter-host wallclock offset.
                                        rx=ack["commit_wall"]
                                        s["clock_offset_bound_s"]=[round(rx-now,3),round(rx-send_wall,3)]
                                    rx=ack["commit_wall"]
                                    bound=[round(rx-now,3),round(rx-send_wall,3)]
                                    minute=str(seq//60)
                                    old=s["clock_bounds_by_minute"].get(minute)
                                    if old is None or max(map(abs,bound))<max(map(abs,old)):
                                        s["clock_bounds_by_minute"][minute]=bound
                                    journal.acknowledge(seq,digest);del pending[seq]
                                s["sender_acked"]+=1
                        except Exception:
                            if not done.is_set():failed.set()
                    ack_thread=threading.Thread(target=ack_reader,daemon=True);ack_thread.start()
                    last=-1
                    while not failed.is_set() and not stop.is_set() and elapsed()<N+DELAY-3:
                        with plock:count=len(pending)
                        if count>=12:stop.wait(.02);continue
                        with journal.connect() as db:
                            row=db.execute("SELECT seq,pts,duration,hash,body,arrival FROM media WHERE seq>? ORDER BY seq LIMIT 1",(last,)).fetchone()
                        if row is None:
                            if elapsed()>N+1 and journal.usage()[0]==0:break
                            stop.wait(.02);continue
                        seq,p,dur,h,data,_=row
                        if stop.wait(len(data)/(mean*RATE)):break
                        with plock:pending[seq]=(h,time.time())
                        put_json(client,{"seq":seq,"pts":p,"duration":dur,"sha256":h,"size":len(data),"epoch":epoch})
                        client.sendall(data);last=seq
                except (OSError,ConnectionError,ValueError):s["connection_failures"]+=1
                finally:
                    done.set()
                    if client:client.close()
                    if ack_thread:ack_thread.join(4)
                    if ack_thread and ack_thread.is_alive():
                        s["alarms"].append("ACK reader stuck");stop.set()
                    rc=finish(sender)
                    s.setdefault("srtla_sender_stop_rc",[]).append(rc)
                    # Termination is requested by supervisor; unexpected process
                    # exit is a gate, never silently treat FFmpeg 251 as clean.
                    if rc not in (-15,0,None):s["alarms"].append("unexpected sender process rc")
            if journal.usage()[0] or elapsed()<N:stop.wait(.25)
    finally:
        stop.set()
        for t in threads:t.join(4)
    s["remaining_unacked"]=journal.usage()[0]
    s["elapsed_s"]=round(elapsed(),3)

def receive_media(root,binaries,key,wire,s):
    journal=Journal(root/"recv.db",N*2*1024**2,True)
    stop=threading.Event();started=threading.Event();lock=threading.Lock()
    start=None;epoch=None;arrivals={};timings=[]
    s.update(receiver_new=0,duplicates=0,ack_lost=0)
    def elapsed():return time.monotonic()-start
    caplog=root/"route-counts.txt"
    with caplog.open("w") as cl,(root/"receiver.log").open("w") as rl:
        cap=sp.Popen(["tcpdump","-tt","-n","-q","-l","-i",WG,"udp","dst","port",str(BASE+1)],stdout=cl,stderr=sp.DEVNULL)
        proc=None;listener=None;active=None
        def collect():
            nonlocal start,epoch,active
            try:
                while not stop.is_set():
                    try:
                        active=listener.accept();s["sessions"]+=1
                        while not stop.is_set():
                            h=get_json(active)
                            if not isinstance(h.get("seq"),int) or not 0<=h["seq"]<N or not isinstance(h.get("size"),int) or not 0<h["size"]<=MAX_PAYLOAD:raise ValueError("header")
                            if epoch is None:
                                epoch=float(h["epoch"])
                                if abs(time.time()-epoch)>30:raise ValueError("clock origin")
                                start=time.monotonic()-(time.time()-epoch)
                                started.set()
                            if float(h["epoch"])!=epoch:raise ValueError("clock changed")
                            data=recvn(active,h["size"])
                            arrival=elapsed()
                            fresh=journal.put(h["seq"],h["pts"],h["duration"],h["sha256"],data,arrival)
                            with lock:
                                if fresh:s["receiver_new"]+=1;arrivals[h["seq"]]=arrival
                                else:s["duplicates"]+=1
                            # Force one post-commit ACK disappearance, after
                            # restoration. Receiver retains durable chunk.
                            if h["seq"]==CUT[0]+1 and not s["ack_lost"]:
                                s["ack_lost"]=1;active.close();break
                            put_json(active,{"seq":h["seq"],"sha256":h["sha256"],"status":"ok","commit_wall":time.time()})
                    except (OSError,ConnectionError):pass
                    except (ValueError,KeyError,TypeError) as e:s["alarms"].append("protocol:"+type(e).__name__);stop.set()
                    finally:
                        if active:active.close()
                        active=None
            except Exception as e:s["alarms"].append("receive:"+type(e).__name__);stop.set()
        out=root/"received.ts";md5=root/"rx.md5";thread=None;decoder=None
        try:
            listener=wire.listen(BASE+2,key)
            proc=sp.Popen([str(binaries/"srtla_rec"),str(BASE+1),"127.0.0.1",str(BASE+2)],stdout=rl,stderr=rl)
            if not control_ready(proc,BASE+1):raise RuntimeError("receiver not bound")
            thread=threading.Thread(target=collect,daemon=True);thread.start()
            if not started.wait(2100):raise RuntimeError("no authenticated media clock")
            with out.open("wb") as f,(root/"decoder.log").open("wb") as err:
                decoder=sp.Popen(decode_cmd("pipe:0",md5),stdin=sp.PIPE,stderr=err)
                for seq in range(N):
                    deadline=seq+DELAY
                    if stop.wait(max(0,deadline-elapsed())):break
                    row=journal.get(seq);release=elapsed()
                    if row is None or row[5]>deadline+.05 or release>deadline+.25:
                        s["alarms"].append(f"PLAYOUT_GAP seq={seq}");break
                    f.write(row[4]);decoder.stdin.write(row[4]);decoder.stdin.flush()
                    timings.append((deadline,release,row[5]))
                decoder.stdin.close()
                s["decoder_rc"]=decoder.wait(timeout=20)
                if s["decoder_rc"]!=0:s["alarms"].append("decoder failed")
        finally:
            stop.set()
            if active:active.close()
            if listener:listener.close()
            if thread:thread.join(5)
            if thread and thread.is_alive():s["alarms"].append("receiver worker stuck")
            s["srtla_receiver_stop_rc"]=finish(proc);finish(cap)
            if decoder and decoder.poll() is None:finish(decoder)
    counts={ip:0 for ip in ADDRESSES["send"]}
    per_window={name:[0,0] for name,_,_,_ in WINDOWS}
    # Parse timestamped capture incrementally. Absolute timestamps not
    # persisted, only per-window counts of actual large UDP datagrams.
    with caplog.open() as lines:
        for line in lines:
            m=re.search(r"^([\d.]+) IP (\d+\.\d+\.\d+\.\d+)\.\d+ > .*UDP, length (\d+)",line)
            if m and m.group(2) in counts and int(m.group(3))>=1000:
                ip=m.group(2);counts[ip]+=1
                t=float(m.group(1))-epoch
                for name,begin,end,which in WINDOWS:
                    if begin+.3<=t<=end-.3:per_window[name][ADDRESSES["send"].index(ip)]+=1
    s["logical_path_large_datagrams"]=list(counts.values())
    s["released_segments"]=len(timings)
    s["min_release_margin_s"]=round(min((x[0]-x[2] for x in timings),default=0),3)
    s["max_release_lateness_s"]=round(max((x[1]-x[0] for x in timings),default=0),3)
    s["fault_windows"]=[]
    for name,begin,end,which in WINDOWS:
        next_begin=min((b for _,b,_,_ in WINDOWS if b>end),default=N)
        cut=[v for k,v in arrivals.items() if begin<=k+1<=end]
        catch=[v for k,v in arrivals.items() if end<k+1<next_begin and v-(k+1)<=2.5]
        first=[v for v in arrivals.values() if end<=v<next_begin]
        s["fault_windows"].append({"name":name,"cut_chunks_delivered":len(cut),
            "path_large_datagrams_during_cut":per_window[name],
            "last_cut_chunk_after_restore_s":round(max(cut)-end,3) if cut else None,
            "first_arrival_after_restore_s":round(min(first)-end,3) if first else None,
            "catchup_to_2_5s_s":round(min(catch)-end,3) if catch else None})
    if len(timings)==N and s.get("decoder_rc")==0:s["received"]=av_summary(out,md5)

def network(folder,role,binaries,output):
    # Failures are mapped to explicit stages, never raw command error text.
    result={"role":role,"status":"probe_not_complete","stun_candidate":False,
            "wg_handshake":False,"media":None,"scope":"two hosted runner candidates; no physical ISP independence"}
    stage="load_signaling"
    ns_added=False
    wg_added=False
    try:
        local=json.loads((folder/"endpoint.json").read_text())
        peer=json.loads((folder/"peer.json").read_text())
        if peer.get("run")!=local.get("run") or peer.get("attempt")!=local.get("attempt") or peer.get("role")!=other(role):
            raise RuntimeError("signaling_mismatch")
        result["distinct_runner_identity"]=local["boot_hash"]!=peer["boot_hash"]
        result["stun_candidate"]=bool(local["stun"]["ok"])
        result["peer_stun_candidate"]=bool(peer["stun"]["ok"])
        if not result["stun_candidate"] or not result["peer_stun_candidate"]:
            result["status"]="stun_probe_failed"; result["stun_failure"]=local["stun"].get("reason")
            return
        public=str(ipaddress.IPv4Address(peer["stun"]["ip"]))
        peer_port=int(peer["stun"]["port"])
        peer_pub=peer["wg_pub"]
        if not ipaddress.ip_address(public).is_global or not 1<=peer_port<=65535 or len(base64.b64decode(peer_pub,validate=True))!=32:
            raise RuntimeError("invalid_peer_fields")
        result["distinct_stun_public_ipv4"]=public!=local["stun"]["ip"]
        if not result["distinct_runner_identity"] and not result["distinct_stun_public_ipv4"]:
            result["status"]="not_distinct_endpoint_identity_or_egress";return
        key=local["srt_secret"] if role=="send" else peer["srt_secret"]
        if not re.fullmatch(r"[0-9a-f]{40}",key): raise RuntimeError("invalid_media_key")
        write_private(folder/"media.key",key.encode())
        stage="create_wireguard_namespace"
        call(["sudo","ip","netns","add",NS]);ns_added=True
        call(["sudo","ip","link","add",WG,"type","wireguard"]);wg_added=True
        call(["sudo","ip","link","set",WG,"netns",NS]);wg_added=False
        call(["sudo","ip","-n",NS,"link","set","lo","up"])
        for ip in ADDRESSES[role]:
            call(["sudo","ip","-n",NS,"address","add",ip+"/24","dev",WG])
        allowed=",".join(ip+"/32" for ip in ADDRESSES[other(role)])
        stage="configure_authenticated_peer"
        call(["sudo","ip","netns","exec",NS,"wg","set",WG,"private-key",folder/"wg.key",
              "listen-port",str(PORT),"peer",peer_pub,"allowed-ips",allowed,
              "endpoint",f"{public}:{peer_port}","persistent-keepalive","2"])
        call(["sudo","ip","-n",NS,"link","set",WG,"mtu","1380","up"])
        stage="direct_wireguard_handshake"
        deadline=time.monotonic()+50
        local_ip=ADDRESSES[role][0];remote=ADDRESSES[other(role)][0]
        pings=[]
        while time.monotonic()<deadline:
            p=call(["sudo","ip","netns","exec",NS,"ping","-n","-I",local_ip,"-c","1","-W","1",remote],check=False,timeout=4)
            h=call(["sudo","ip","netns","exec",NS,"wg","show",WG,"latest-handshakes"]).stdout.decode().strip().split()
            if p.returncode==0 and h and int(h[-1])>0:
                m=re.search(r"time[=<]([\d.]+) ms",p.stdout.decode(errors="replace"))
                if m: pings.append(float(m.group(1)))
                result["wg_handshake"]=True
                break
        if not result["wg_handshake"]:
            result["status"]="direct_udp_peer_handshake_not_established"
            result["probe_seconds"]=50
            return
        result["first_authenticated_roundtrip_ms"]=pings[0] if pings else None
        result["status"]="wireguard_established_media_started"
        stage="srtla_media"
        script=pathlib.Path(__file__).resolve()
        report=folder/"media.json"
        folder2=folder/"media"
        folder2.mkdir(exist_ok=True)
        p=call(["sudo","ip","netns","exec",NS,"python3",script,"--phase","media","--role",role,
                "--folder",folder2,"--srtla-dir",binaries,"--secret-file",folder/"media.key","--output",report],
                check=False,timeout=4300)
        if report.exists():
            result["media"]=json.loads(report.read_text())
            result["status"]="media_endpoint_completed"
        else:
            result["status"]="media_endpoint_failed"
        stats=call(["sudo","ip","netns","exec",NS,"wg","show",WG,"transfer"],check=False).stdout.decode().strip().split()
        if len(stats)>=3: result["wg_encrypted_transfer_bytes"]=[int(stats[-2]),int(stats[-1])]
        result["media_process_rc"]=p.returncode
    except (Exception,sp.SubprocessError) as exc:
        result["status"]="blocked_at_"+stage
        result["failure_kind"]=type(exc).__name__
    finally:
        if ns_added: call(["sudo","ip","netns","delete",NS],check=False)
        if wg_added: call(["sudo","ip","link","delete",WG],check=False)
        output.write_text(json.dumps(result,indent=2)+"\n")
        print(json.dumps(result,indent=2),flush=True)

def compare(a,b):
    m=a.get("media") or {};n=b.get("media") or {}
    source=m.get("source") or {};received=n.get("received") or {}
    wan=all(x.get("wg_handshake") and x.get("distinct_runner_identity") and x.get("distinct_stun_public_ipv4") and x.get("media_process_rc")==0 for x in (a,b))
    paths=n.get("logical_path_large_datagrams",[])
    bounds=m.get("clock_bounds_by_minute",{})
    clock_coverage=len(bounds)==30
    clock_error=max((max(map(abs,x)) for x in bounds.values()),default=999)
    sf={x["name"]:x for x in m.get("fault_windows",[])}
    rf={x["name"]:x for x in n.get("fault_windows",[])}
    def observed(name,begin,end,which):
        x=sf.get(name,{});y=rf.get(name,{})
        cut_ok=x.get("start_s") is not None and x.get("end_s") is not None and end-begin-.5<=x["end_s"]-x["start_s"]<=end-begin+1
        count_ok=x.get("egress_drops",0)>0
        path_hits=y.get("path_large_datagrams_during_cut",[0,0])
        if which is None:count_ok=count_ok and x.get("ingress_drops",0)>0
        else:count_ok=count_ok and path_hits[1-which]>0 and path_hits[which]==0
        return bool(cut_ok and count_ok and y.get("cut_chunks_delivered")==end-begin+1 and y.get("catchup_to_2_5s_s") is not None)
    window_checks={name:observed(name,b,e,p) for name,b,e,p in WINDOWS}
    gates={"authenticated_public_endpoint_path":bool(wan),"both_logical_routes":len(paths)==2 and min(paths)>10,
           "exact_ts_frames_audio_pts":bool(source and source==received and source.get("decoded_video_frames")==N*FPS and source.get("av",{}).get("marker_pass")),
           "all_acked_and_released":m.get("sender_acked")==N and m.get("remaining_unacked")==0 and n.get("released_segments")==N,
           "no_alarms":m.get("alarms")==[] and n.get("alarms")==[],
           "clean_decoder_and_receiver_shutdown":n.get("decoder_rc")==0 and n.get("srtla_receiver_stop_rc") in (-15,0),
           "all_fault_windows_observed_and_caught_up":all(window_checks.values()),
           "reconnected":m.get("sessions",0)>=6 and n.get("sessions",0)>=6,
           "durable_ack_replay":n.get("ack_lost")==1 and n.get("duplicates",0)>=1,
           "margin_after_sampled_clock_bound":clock_coverage and n.get("min_release_margin_s",0)-clock_error>=5}
    return {"scope":"30min 1080p50 protected public WAN over one authenticated WireGuard tunnel; two logical SRTLA source paths, not distinct physical ISPs or SDI",
            "expected_frames":N*FPS,"max_sampled_clock_error_bound_s":clock_error,"clock_coverage_minutes":len(bounds),"window_checks":window_checks,"checks":gates,"passed":all(gates.values()),"endpoint_reports":[a,b]}
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--role",choices=ROLES)
    p.add_argument("--phase",choices=["prepare","envelope","receive-envelope","network","media","compare"],required=True)
    p.add_argument("--folder",type=pathlib.Path)
    p.add_argument("--output",type=pathlib.Path)
    p.add_argument("--srtla-dir",type=pathlib.Path)
    p.add_argument("--secret-file",type=pathlib.Path)
    p.add_argument("--send-report",type=pathlib.Path)
    p.add_argument("--receive-report",type=pathlib.Path)
    a=p.parse_args()
    if a.phase=="compare":
        def read_report(path):
            return json.loads(path.read_text()) if path and path.exists() else {"status":"peer_report_missing"}
        summary=compare(read_report(a.send_report),read_report(a.receive_report))
        a.output.write_text(json.dumps(summary,indent=2)+"\n")
        print(json.dumps(summary,indent=2))
        return 0 if summary["passed"] else 1
    if a.phase=="prepare": prepare(a.folder,a.role)
    elif a.phase=="envelope": envelope(a.folder,a.role)
    elif a.phase=="receive-envelope": receive_envelope(a.folder,a.role)
    elif a.phase=="network": network(a.folder,a.role,a.srtla_dir,a.output)
    elif a.phase=="media": media(a.folder,a.role,a.srtla_dir,a.secret_file,a.output)
    return 0

if __name__=="__main__":
    try: raise SystemExit(main())
    except Exception as e:
        # Avoid traceback including command arguments and secrets.
        print("Fredo WAN lab halted:",type(e).__name__,flush=True)
        raise SystemExit(1) from None
