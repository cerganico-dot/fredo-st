"""Fredo ST loopback-only authenticated WebRTC signaling lab; no media relay."""
import collections, hashlib, http.server, json, os, pathlib, re, secrets, threading, time
from urllib.parse import urlsplit

ROOT = pathlib.Path(__file__).parent
MAX_BODY = 32768
MAX_PENDING = 32
SESSION_TTL = 180
ROLES = {"director", "camera", "talent"}
ID = re.compile(r"^[a-z0-9_-]{1,32}$")

def validate_sdp(sdp, expected):
    if not isinstance(sdp, str) or len(sdp) > 24000 or "\x00" in sdp:
        raise ValueError("invalid SDP")
    lines = [l.strip() for l in sdp.splitlines() if l.strip()]
    sections = [i for i,l in enumerate(lines) if l.startswith("m=")]
    if len(sections) != 1:
        raise ValueError("exactly one audio media section required")
    m = lines[sections[0]].split()
    if len(m) < 4 or m[0] != "m=audio" or not m[1].isdigit() or int(m[1]) == 0 or m[2] != "UDP/TLS/RTP/SAVPF":
        raise ValueError("DTLS-SRTP audio only")
    media = lines[sections[0]:]
    directions = [l for l in media if l in {"a=sendrecv","a=sendonly","a=recvonly","a=inactive"}]
    if directions != ["a="+expected]:
        raise ValueError("media direction not allowed for this role")
    fingerprints = [l for l in lines if l.startswith("a=fingerprint:sha-256 ")]
    if not fingerprints or not all(re.fullmatch(r"a=fingerprint:sha-256 (?:[0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2}",l) for l in fingerprints):
        raise ValueError("DTLS SHA-256 fingerprint required")

class Broker:
    def __init__(self, devices):
        if not isinstance(devices,dict) or not devices:
            raise ValueError("device registry required")
        self.devices = {}
        seen = set()
        for identifier, entry in devices.items():
            token = entry.get("token","")
            role = entry.get("role")
            if not ID.fullmatch(identifier) or role not in ROLES or not isinstance(token,str) or len(token)<32 or token in seen:
                raise ValueError("invalid or duplicate device/token")
            seen.add(token)
            self.devices[identifier] = (role, hashlib.sha256(token.encode()).digest())
        self.inboxes = {d:collections.deque() for d in self.devices}
        self.sessions = {}
        self.lock = threading.Lock()

    def authenticate(self, header):
        if not header or not header.startswith("Bearer ") or len(header)>260:
            return None
        digest = hashlib.sha256(header[7:].encode()).digest()
        for identifier,(_,expected) in self.devices.items():
            if secrets.compare_digest(digest,expected):
                return identifier
        return None

    def clean(self):
        now=time.monotonic()
        expired = [k for k,v in self.sessions.items() if v["expires"] <= now]
        for k in expired:
            del self.sessions[k]
        for q in self.inboxes.values():
            for item in list(q):
                if item["session"] not in self.sessions:
                    q.remove(item)

    def info(self,who):
        role=self.devices[who][0]
        return {"id":who,"role":role,"peers":[{"id":i,"role":r} for i,(r,_) in self.devices.items() if (role=="director" and r in {"camera","talent"}) or (r=="director" and role in {"camera","talent"})]}

    def poll(self,who):
        with self.lock:
            self.clean()
            q=self.inboxes[who]
            result=list(q)
            q.clear()
            return result

    def relay(self,who,body):
        if not isinstance(body,dict) or set(body)-{"type","target","session","sdp"}:
            raise ValueError("unknown fields; sender identity is server assigned")
        mode=body.get("type")
        if mode not in {"offer","answer"}:
            raise ValueError("only complete offer/answer accepted")
        with self.lock:
            self.clean()
            role=self.devices[who][0]
            if mode=="offer":
                if set(body)!={"type","target","sdp"}:
                    raise ValueError("offer fields")
                dest=body["target"]
                if not isinstance(dest,str) or dest not in self.devices or role!="director" or self.devices[dest][0] not in {"camera","talent"}:
                    raise PermissionError("route forbidden")
                direct=self.devices[dest][0]=="talent"
                validate_sdp(body["sdp"],"sendonly" if direct else "sendrecv")
                if len(self.sessions)>=MAX_PENDING or len(self.inboxes[dest])>=MAX_PENDING:
                    raise OverflowError("too many pending sessions")
                if any(v["director"]==who and v["peer"]==dest and not v["answered"] for v in self.sessions.values()):
                    raise PermissionError("pending offer")
                sid=secrets.token_urlsafe(18)
                self.sessions[sid]={"director":who,"peer":dest,"ifb":direct,"answered":False,"expires":time.monotonic()+SESSION_TTL}
            else:
                if set(body)!={"type","session","sdp"} or not isinstance(body.get("session"),str):
                    raise ValueError("answer fields")
                sid=body["session"]
                sess=self.sessions.get(sid)
                if not sess or sess["peer"]!=who or sess["answered"]:
                    raise PermissionError("answer does not match pending offer")
                validate_sdp(body["sdp"],"recvonly" if sess["ifb"] else "sendrecv")
                dest=sess["director"]
                if len(self.inboxes[dest])>=MAX_PENDING:
                    raise OverflowError("recipient queue full")
                sess["answered"]=True
            self.inboxes[dest].append({"from":who,"type":mode,"session":sid,"sdp":body["sdp"]})
            return {"session":sid}

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass  # don't retain SDP, tokens, addresses, or access logs
    def reply(self,code,body,mime="application/json"):
        payload=json.dumps(body).encode() if mime=="application/json" else body
        self.send_response(code)
        self.send_header("Content-Type",mime)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; connect-src 'self'; style-src 'self'; media-src 'self' blob:; frame-ancestors 'none'")
        self.send_header("Content-Length",str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def device(self):
        who=self.server.broker.authenticate(self.headers.get("Authorization"))
        if not who:
            self.reply(401,{"error":"unauthorized"})
        return who

    def do_GET(self):
        path=urlsplit(self.path).path
        if path in {"/","/peer.js"}:
            f=ROOT / ("index.html" if path=="/" else "peer.js")
            return self.reply(200,f.read_bytes(),"text/html; charset=utf-8" if path=="/" else "text/javascript; charset=utf-8")
        if path not in {"/me","/inbox"}:
            return self.reply(404,{"error":"not found"})
        who=self.device()
        if who:
            return self.reply(200,self.server.broker.info(who) if path=="/me" else self.server.broker.poll(who))

    def do_POST(self):
        if urlsplit(self.path).path!="/signal":
            return self.reply(404,{"error":"not found"})
        who=self.device()
        if not who:
            return
        try:
            n=int(self.headers.get("Content-Length","-1"))
            if not 0<n<=MAX_BODY or self.headers.get_content_type()!="application/json":
                return self.reply(400,{"error":"invalid request body"})
            self.connection.settimeout(4)
            body=json.loads(self.rfile.read(n))
            return self.reply(200,self.server.broker.relay(who,body))
        except PermissionError as ex:
            return self.reply(403,{"error":str(ex)})
        except OverflowError:
            return self.reply(429,{"error":"queue full"})
        except (ValueError,TypeError,TimeoutError):
            return self.reply(400,{"error":"invalid signaling message or policy"})

def create_server(devices,port=0):
    server=http.server.ThreadingHTTPServer(("127.0.0.1",port),Handler)
    server.broker=Broker(devices)
    return server

if __name__=="__main__":
    config=os.environ.get("FREDO_DEVICES_JSON")
    if not config:
        raise SystemExit("FREDO_DEVICES_JSON must contain independently generated device tokens")
    server=create_server(json.loads(config),int(os.environ.get("FREDO_PORT","8080")))
    print("Fredo intercom lab listening locally on port",server.server_port,flush=True)
    server.serve_forever()
