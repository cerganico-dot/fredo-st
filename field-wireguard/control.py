"""Private-lab Core control plane; operator and per-node credentials are separated."""
import argparse,base64,ipaddress,json,os,pathlib,secrets,threading,time,urllib.request,urllib.parse
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from node import validate,FORMATS,PRIVATE
ROOT=pathlib.Path(__file__).resolve().parent

def private(host):return any(ipaddress.IPv4Address(host) in net for net in PRIVATE)
class Control:
    def __init__(self,manifest,store,operator,node_tokens):
        self.m=validate(manifest);self.store=pathlib.Path(store);self.lock=threading.RLock();self.csrf=secrets.token_urlsafe(24);self.operator=operator;self.tokens=node_tokens
        if len(operator)<16 or set(node_tokens)!=set(manifest['nodes']) or any(len(v)<24 for v in node_tokens.values()) or len(set([operator,*node_tokens.values()]))!=len(node_tokens)+1:raise ValueError('distinct operator and node credentials required')
        self.routes={r['id']:r for r in manifest['routes']};self.desired={r['id']:{'enabled':True,'format':r.get('format'),'bitrate_mbps':r.get('bitrate_mbps')} for r in manifest['routes']}; self.reports={}
        if self.store.exists():
            data=json.loads(self.store.read_text());
            if set(data)!=set(self.routes):raise ValueError('saved state does not match manifest')
            for rid,config in data.items():self.valid(rid,config)
            self.desired=data
    def valid(self,rid,c):
        r=self.routes[rid]
        if set(c)!={'enabled','format','bitrate_mbps'} or type(c['enabled']) is not bool:raise ValueError('invalid settings')
        if r['kind']=='av':
            if c['format'] not in FORMATS or type(c['bitrate_mbps']) is not int or not 4<=c['bitrate_mbps']<=22:raise ValueError('invalid video profile')
        elif c['format'] is not None or c['bitrate_mbps'] is not None:raise ValueError('audio route')
    def change(self,rid,c):
        self.valid(rid,c)
        with self.lock:
            new={**self.desired,rid:dict(c)};self.store.parent.mkdir(parents=True,exist_ok=True);tmp=self.store.with_suffix('.tmp');tmp.write_text(json.dumps(new,indent=2));tmp.replace(self.store);self.desired=new
    def heartbeat(self,node,data,peer=None):
        if data.get('node')!=node or not isinstance(data.get('routes'),list):raise ValueError('node mismatch')
        rows={};expected={r['id']:('tx' if r['from']==node else 'rx') for r in self.routes.values() if node in (r['from'],r['to'])}
        for r in data['routes']:
            rid=r['id'];side=r['side'];state=r['state']
            if rid in rows or expected.get(rid)!=side or state not in ('idle','connecting','flowing','stalled','retrying','disabled','reconfiguring'):raise ValueError('invalid route report')
            row={'side':side,'state':state}
            for key in ('generation','restarts','out_time_us','frames','bitrate_reported','progress_age_s','format','target_mbps'):
                v=r.get(key)
                if v is not None and (type(v) not in (str,int,float) or len(str(v))>64):raise ValueError('bad metric')
                row[key]=v
            rows[rid]=row
        if set(rows)!=set(expected):raise ValueError('missing route report')
        with self.lock:
            self.reports[node]=(time.monotonic(),rows,peer)
            return {rid:dict(self.desired[rid]) for rid in expected if expected[rid]=='tx'}
    def state(self):
        with self.lock:
            now=time.monotonic(); nodes={n:{'age_s':round(now-self.reports[n][0],1) if n in self.reports else None,'online':n in self.reports and now-self.reports[n][0]<5,'peer':self.reports[n][2] if n in self.reports else None} for n in self.m['nodes']}
            def report(n,rid):
                if not nodes[n]['online']:return {'state':'offline'}
                return self.reports[n][1].get(rid,{'state':'unknown'})
            return {'nodes':nodes,'routes':[{'id':rid,'event':r['event'],'role':r['role'],'from':r['from'],'to':r['to'],'kind':r['kind'],'desired':dict(self.desired[rid]),'tx':report(r['from'],rid),'rx':report(r['to'],rid)} for rid,r in self.routes.items()]}

def server(control,bind='127.0.0.1',port=8780,pairing=None):
    auth='Basic '+base64.b64encode(('operator:'+control.operator).encode()).decode()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def send(self,code,body,typ='application/json'):
            self.send_response(code);self.send_header('Content-Type',typ);self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def operator(self):
            if secrets.compare_digest(self.headers.get('Authorization','').encode(),auth.encode()):return True
            self.send_response(401); self.send_header('WWW-Authenticate','Basic realm="Fredo Control"');self.send_header('Content-Length','0');self.end_headers();return False
        def body(self):
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=131072 or self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('invalid body')
            return json.loads(self.rfile.read(n))
        def do_GET(self):
            if pairing and self.path.startswith('/pair/'):
                if time.monotonic()>pairing['expires'] or not secrets.compare_digest(self.path.encode(),('/pair/'+pairing['token']).encode()):return self.send(404,b'{}')
                return self.send(200,pairing['bytes'],'application/zip')
            if not self.operator():return
            if self.path=='/':return self.send(200,(ROOT/'panel.html').read_text(encoding='utf-8').replace('__CSRF__',control.csrf).encode(),'text/html; charset=utf-8')
            if self.path=='/api/state':return self.send(200,json.dumps(control.state()).encode())
            self.send(404,b'{}')
        def do_POST(self):
            try:
                if self.path.startswith('/api/node/'):
                    node=self.path.split('/')[-1];token=control.tokens.get(node)
                    if token is None or not secrets.compare_digest(self.headers.get('Authorization','').encode(),('Bearer '+token).encode()):return self.send(403,b'{}')
                    return self.send(200,json.dumps(control.heartbeat(node,self.body(),self.client_address[0])).encode())
                if not self.operator():return
                if self.path!='/api/route':return self.send(404,b'{}')
                if not secrets.compare_digest(self.headers.get('X-Fredo-Control','').encode(),control.csrf.encode()):return self.send(403,b'{}')
                data=self.body();control.change(data['id'],data['desired']);return self.send(202,b'{"accepted":true}')
            except (ValueError,TypeError,KeyError,AttributeError):self.send(400,b'{"error":"invalid request"}')
    return ThreadingHTTPServer((bind,port),Handler)

class NodeBridge:
    """Nonblocking heartbeat: controller outage never stops local media supervision."""
    def __init__(self,url,node,token):
        u=urllib.parse.urlparse(url)
        if u.scheme not in ('http','https') or not u.hostname or not private(u.hostname) or u.path not in ('','/') or u.username or u.password or u.query or u.fragment or len(token)<24:raise ValueError('private control URL and node credential required')
        self.url=url.rstrip('/')+'/api/node/'+node;self.token=token;self.lock=threading.Lock();self.pending=None;self.busy=False
    def submit(self,status):
        with self.lock:
            if self.busy:return
            self.busy=True
        def task():
            try:
                req=urllib.request.Request(self.url,data=json.dumps(status).encode(),headers={'Content-Type':'application/json','Authorization':'Bearer '+self.token})
                with urllib.request.urlopen(req,timeout=1.5) as r: desired=json.loads(r.read(131072))
                if not isinstance(desired,dict):return
                with self.lock:self.pending=desired
            except (OSError,ValueError):pass
            finally:
                with self.lock:self.busy=False
        threading.Thread(target=task,daemon=True).start()
    def take(self):
        with self.lock:d=self.pending;self.pending=None;return d

def main():
    p=argparse.ArgumentParser();p.add_argument('--manifest',required=True);p.add_argument('--state',required=True);p.add_argument('--bind',default='127.0.0.1');p.add_argument('--port',type=int,default=8780);a=p.parse_args()
    if not private(a.bind):p.error('private IPv4 only')
    m=json.loads(pathlib.Path(a.manifest).read_text());tokens={n:os.environ.get('FREDO_CONTROL_'+n,'') for n in m['nodes']};ctl=Control(m,a.state,os.environ.get('FREDO_OPERATOR_PASSWORD',''),tokens);web=server(ctl,a.bind,a.port)
    print(f'Fredo Control http://{a.bind}:{a.port}',flush=True)
    try:web.serve_forever()
    except KeyboardInterrupt:pass
    finally:web.server_close()
if __name__=='__main__':main()
