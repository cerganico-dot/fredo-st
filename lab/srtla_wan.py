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

def download_artifact(name,filename,dest,timeout=120):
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

def media(folder,role,binaries,secret_file,output):
    # Fail closed: SRTLA runs only in namespace with loopback + authenticated
    # WireGuard interface, not on public host. No public service is bound.
    links=json.loads(call(["ip","-j","link","show"]).stdout)
    if set(x["ifname"] for x in links)!={"lo",WG}: raise RuntimeError("unsafe_namespace")
    addresses=json.loads(call(["ip","-j","address","show","dev",WG]).stdout)[0]["addr_info"]
    ips={a["local"] for a in addresses if a["family"]=="inet"}
    if not set(ADDRESSES[role])<=ips: raise RuntimeError("unexpected_wg_inner_addresses")
    upstream=call(["git","-C",binaries,"rev-parse","HEAD"]).stdout.decode().strip()
    if upstream!=UPSTREAM: raise RuntimeError("unexpected_srtla_commit")
    key=secret_file.read_text().strip()
    if not re.fullmatch(r"[0-9a-f]{40}",key): raise RuntimeError("invalid_ephemeral_srt_key")
    opts=f"latency=3000000&lossmaxttl=40&enforced_encryption=1&pbkeylen=32&passphrase={key}"
    ff=["ffmpeg","-nostdin","-hide_banner","-v","warning"]
    port=20310
    result={"role":role,"expected_frames":500}
    if role=="receive":
        out=folder/"received.ts"
        ffproc=rec=cap=None
        caplog=folder/"route-counts.txt"
        try:
            with (folder/"receiver.log").open("w") as rlog,(folder/"srtla_rec.log").open("w") as slog,caplog.open("w") as clog:
                cap=sp.Popen(["tcpdump","-n","-q","-l","-i",WG,"udp","dst","port",str(port+1)],
                             stdout=clog,stderr=sp.DEVNULL)
                ffproc=sp.Popen(ff+["-y","-i",f"srt://127.0.0.1:{port+2}?mode=listener&{opts}",
                                     "-t","20","-map","0:v:0","-c","copy",str(out)],
                                stdout=sp.DEVNULL,stderr=rlog)
                result["receiver_bound"]=control_ready(ffproc,port+2)
                if result["receiver_bound"]:
                    rec=sp.Popen([str(binaries/"srtla_rec"),str(port+1),"127.0.0.1",str(port+2)],
                               stdout=slog,stderr=slog)
                    result["srtla_receiver_bound"]=control_ready(rec,port+1)
                    if result["srtla_receiver_bound"]:
                        try: ffproc.wait(timeout=80)
                        except sp.TimeoutExpired: result["timed_out"]=True
        finally:
            result["receiver_rc"]=finish(ffproc)
            finish(rec);finish(cap)
        counts={ip:0 for ip in ADDRESSES["send"]}
        for line in caplog.read_text(errors="replace").splitlines():
            m=re.search(r"IP (\d+\.\d+\.\d+\.\d+)\.\d+ > .*UDP, length (\d+)",line)
            if m and m.group(1) in counts and int(m.group(2))>=1000:
                counts[m.group(1)]+=1
        result["logical_path_large_datagrams"]=list(counts.values())
        result["received"]=frame_summary(out)
    else:
        source=folder/"source.ts"
        call(["ffmpeg","-nostdin","-v","error","-y","-f","lavfi","-i","testsrc2=size=640x360:rate=25",
              "-t","26","-an","-c:v","libx264","-threads","2","-preset","ultrafast","-g","25",
              "-f","mpegts",source],timeout=100)
        result["source"]=frame_summary(source,500)
        ipsfile=folder/"paths.txt"
        ipsfile.write_text("\n".join(ADDRESSES["send"])+"\n")
        send=tx=None
        try:
            with (folder/"srtla_send.log").open("w") as slog,(folder/"sender.log").open("w") as tlog:
                time.sleep(3)
                send=sp.Popen([str(binaries/"srtla_send"),str(port),ADDRESSES["receive"][0],
                               str(port+1),str(ipsfile)],stdout=slog,stderr=slog)
                result["srtla_sender_bound"]=control_ready(send,port)
                if result["srtla_sender_bound"]:
                    time.sleep(3)
                    tx=sp.Popen(ff+["-re","-i",str(source),"-map","0:v:0","-c","copy","-f","mpegts",
                                    f"srt://127.0.0.1:{port}?mode=caller&{opts}"],
                                stdout=sp.DEVNULL,stderr=tlog)
                    try: tx.wait(timeout=45)
                    except sp.TimeoutExpired: result["timed_out"]=True
        finally:
            result["sender_rc"]=finish(tx)
            finish(send)
    output.write_text(json.dumps(result,indent=2)+"\n")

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
                check=False,timeout=190)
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
    result={"scope":"two independently allocated CI VMs over public UDP WireGuard, media in authenticated overlay; not independent Starlink/5G ISPs",
            "passed":False,"endpoint_status":[a.get("status"),b.get("status")]}
    m=a.get("media") or {};n=b.get("media") or {}
    sender=m.get("source") or {};receiver=n.get("received") or {}
    # Distinct globally addressed STUN observations + confirmed encrypted
    # handshakes on both peers + complete decoded frames on actual remote VM.
    wan=all(x.get("wg_handshake") and x.get("distinct_runner_identity") and x.get("distinct_stun_public_ipv4") for x in (a,b))
    paths=n.get("logical_path_large_datagrams") or []
    result.update(authenticated_public_endpoint_path=bool(wan),expected_frames=500,
          decoded_remote_frames=receiver.get("frames",0),
          frame_hashes_relative_pts_match=bool(sender.get("digest") and sender.get("digest")==receiver.get("digest")),
          two_logical_paths_observed=len(paths)==2 and all(x>10 for x in paths),
          logical_path_large_datagrams=paths,
          endpoint_reports=[a,b])
    result["passed"]=bool(wan and all(x.get("media") for x in (a,b)) and
                           receiver.get("strict") and sender.get("strict") and
                           sender.get("frames")==500 and receiver.get("frames")==500 and
                           result["frame_hashes_relative_pts_match"] and
                           result["two_logical_paths_observed"] and n.get("receiver_rc")==0)
    return result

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
