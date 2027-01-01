"""Two independent network namespaces on one CI host; never call this public WAN."""
import json, pathlib, subprocess as sp, tempfile, time, os, secrets, sys
ROOT=pathlib.Path(__file__).resolve().parents[1]/"field-wireguard"
sys.path.insert(0,str(ROOT))
from main_wan import compare
def cmd(*parts):return sp.check_output([str(p) for p in parts],text=True)
ns1,ns2="fredoedge","fredocore"
with tempfile.TemporaryDirectory() as tmp:
    tmp=pathlib.Path(tmp)
    key=tmp/"session.key";key.write_text(secrets.token_hex(20));key.chmod(0o600)
    ps=[]
    try:
        cmd("sudo","ip","netns","add",ns1);cmd("sudo","ip","netns","add",ns2)
        cmd("sudo","ip","link","add","edgev","type","veth","peer","name","corev")
        for ns,dev,ip in ((ns1,"edgev","10.203.41.1"),(ns2,"corev","10.203.41.10")):
            cmd("sudo","ip","link","set",dev,"netns",ns)
            cmd("sudo","ip","-n",ns,"link","set",dev,"name","fwg0")
            cmd("sudo","ip","-n",ns,"link","set","lo","up")
            cmd("sudo","ip","-n",ns,"address","add",ip+"/24","dev","fwg0")
            cmd("sudo","ip","-n",ns,"link","set","fwg0","up")
        a=cmd("sudo","ip","netns","exec",ns1,"readlink","/proc/self/ns/net").strip()
        b=cmd("sudo","ip","netns","exec",ns2,"readlink","/proc/self/ns/net").strip()
        assert a!=b
        cmd("sudo","ip","netns","exec",ns1,"ping","-c","1","-W","1","10.203.41.10")
        for role,ns in (("receive",ns2),("send",ns1)):
            f=tmp/role;f.mkdir()
            ps.append(sp.Popen(["sudo","ip","netns","exec",ns,"python3",str(ROOT/"main_wan.py"),"--phase","media","--role",role,
                "--folder",str(f),"--srtla-dir",str(ROOT),"--secret-file",str(key),"--output",str(f/"media.json")]))
        for p in ps:assert p.wait(timeout=140)==0
        # Sanitize output; the WAN condition intentionally remains false.
        tx=json.loads((tmp/"send"/"media.json").read_text());rx=json.loads((tmp/"receive"/"media.json").read_text())
        result=compare({"media":tx},{"media":rx})
        result["scope"]="two isolated network namespaces on ONE CI host (veth), not public WAN/physical route"
        result["distinct_network_namespaces"]=True
        result["namespace_passed"]=bool(result["sender_rc"]==result["receiver_rc"]==0
                and result["sender_generations"]==result["receiver_generations"]==1
                and result["all_receiver_frames_relative_pts_hash_match"]
                and result["receiver_frames"]>=360
                and result["video"]==[1920,1080,"30000/1001","h264"]
                and result["audio"][:3]==["aac","48000",2]
                and result["receiver_strict_av"] and tx["trace"]["strict"]
                and result["longest_simultaneous_s"]>=5
                and result["missing_file_rejected"] and result["source_preflight"]=={"silent":True,"audio_fixture":True})
        pathlib.Path("namespace-verdict.json").write_text(json.dumps(result,indent=2)+"\n")
        print(json.dumps(result,indent=2),flush=True)
        assert result["namespace_passed"]
    finally:
        for p in ps:
            if p.poll() is None:p.terminate()
        for ns in (ns1,ns2):
            sp.run(["sudo","ip","netns","delete",ns],capture_output=True)
