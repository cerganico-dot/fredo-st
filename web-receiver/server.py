"""Fredo ST prototype: encrypted local SRT ingest, Web MSE fan-out over private HTTPS."""
import argparse, base64, collections, getpass, ipaddress, json, os, pathlib, secrets, struct, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT=pathlib.Path(__file__).resolve().parent
MAX_BOX=16*1024*1024
# All broadcast rates are exact rational clocks; 720p remains a legacy recovery option.
FORMATS={'720p30':(1280,720,'30',15,0.5),'1080p2997':(1920,1080,'30000/1001',15,1001/2000),'1080p30':(1920,1080,'30',15,0.5),'1080p50':(1920,1080,'50',25,0.5),'1080p5994':(1920,1080,'60000/1001',30,1001/2000),'1080p60':(1920,1080,'60',30,0.5)}
class Feed:
    def __init__(self, target_mbps=4, gop_seconds=0.5):
        self.target_mbps=target_mbps; self.gop_seconds=gop_seconds; self.rate_samples=collections.deque(maxlen=20)
        self.cv=threading.Condition(); self.init=b''; self.fragments=collections.deque(maxlen=4); self.seq=0; self.ended=False; self.clients={}; self.started=time.time()
    def publish(self, stream):
        init=b''; moof=None
        def read(n):
            data=stream.read(n)
            if len(data)!=n: raise EOFError()
            return data
        try:
            while True:
                head=read(8); size,typ=struct.unpack('>I4s',head)
                if size<8 or size>MAX_BOX: raise ValueError('invalid MP4 box')
                box=head+read(size-8)
                if typ in (b'ftyp',b'moov'):
                    init+=box
                    if typ==b'moov':
                        with self.cv: self.init=init; self.cv.notify_all()
                elif typ==b'moof': moof=box
                elif typ==b'mdat' and moof is not None:
                    with self.cv:
                        self.seq+=1; self.fragments.append((self.seq,moof+box)); self.rate_samples.append((time.monotonic(),len(moof)+len(box))); self.cv.notify_all()
                    moof=None
        except (EOFError,ValueError): pass
        finally:
            with self.cv: self.ended=True; self.cv.notify_all()
    def status(self):
        with self.cv:
            now=time.time(); samples=list(self.rate_samples); span=samples[-1][0]-samples[0][0] if len(samples)>1 else 0
            # One fMP4 fragment per fixed GOP; exclude first fragment.
            rate=round(sum(n for _,n in samples[1:])*8/((len(samples)-1)*self.gop_seconds)/1e6,2) if len(samples)>=3 and not self.ended else None
            return {'target_video_mbps':self.target_mbps,'generated_payload_mbps':rate,'service':'Fredo ST','protocol':'SRT → fragmented MP4/MSE','fragments':self.seq,'source_ended':self.ended,'receivers':[{**v,'age_s':round(now-v['seen'],1)} for v in self.clients.values() if now-v['seen']<15]}

def make_handler(control, token, allowed, operator_ip):
    auth='Basic '+base64.b64encode(('fredo:'+token).encode()).decode()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_): pass
        def authorized(self):
            if self.client_address[0] not in allowed:
                self.send_response(403); self.send_header('Content-Length','0'); self.end_headers(); return False
            if secrets.compare_digest(self.headers.get('Authorization','').encode(),auth.encode()): return True
            self.send_response(401); self.send_header('WWW-Authenticate','Basic realm="Fredo ST"'); self.send_header('Content-Length','0'); self.end_headers(); return False
        def send(self, payload, typ='application/json', status=200):
            self.send_response(status); self.send_header('Content-Type',typ); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Content-Length',str(len(payload))); self.end_headers(); self.wfile.write(payload)
        def do_GET(self):
            if not self.authorized(): return
            if self.path=='/': return self.send((ROOT/'viewer.html').read_bytes(),'text/html; charset=utf-8')
            if self.path=='/operator':
                if self.client_address[0]!=operator_ip: return self.send(b'operator only','text/plain',403)
                page=(ROOT/'operator.html').read_text(encoding='utf-8').replace('__CONTROL_TOKEN__',control.csrf)
                return self.send(page.encode(),'text/html; charset=utf-8')
            if self.path=='/api/status':
                state=control.status(); state['operator']=self.client_address[0]==operator_ip
                return self.send(json.dumps(state).encode())
            if self.path!='/live': return self.send(b'not found','text/plain',404)
            feed=control.feed
            with feed.cv:
                feed.cv.wait_for(lambda: (feed.init and feed.fragments) or feed.ended,timeout=20)
                init=feed.init
                seq=feed.fragments[-1][0]-1 if feed.fragments else 0
            if not init or not seq and not feed.fragments: return self.send(b'source not ready','text/plain',503)
            self.send_response(200); self.send_header('Content-Type','video/mp4'); self.send_header('Cache-Control','no-store'); self.send_header('Connection','close'); self.end_headers()
            self.connection.settimeout(8)
            try:
                self.wfile.write(init); self.wfile.flush()
                while True:
                    with feed.cv:
                        feed.cv.wait_for(lambda: feed.seq>seq or feed.ended,timeout=8)
                        pending=[(n,data) for n,data in feed.fragments if n>seq]
                        ended=feed.ended
                    if not pending: break
                    if pending[0][0]!=seq+1: break # slow client reconnects instead of silently dropping
                    for seq,data in pending: self.wfile.write(data); self.wfile.flush()
                    if ended: break
            except (OSError,TimeoutError): pass
        def do_POST(self):
            if not self.authorized(): return
            if self.path=='/api/control':
                if self.client_address[0]!=operator_ip or not secrets.compare_digest(self.headers.get('X-Fredo-Control','').encode(),control.csrf.encode()): return self.send(b'forbidden','text/plain',403)
                try:
                    n=int(self.headers.get('Content-Length','0'))
                    if not 1<=n<=2048 or self.headers.get('Content-Type','').split(';')[0]!='application/json': raise ValueError()
                    config=json.loads(self.rfile.read(n)); control.validate(config)
                    if config==control.config and not control.feed.ended and control.phase!='reconfiguring': return self.send(b'{"unchanged":true}')
                    if not control.change(config): return self.send(b'{"error":"restart in progress"}',status=409)
                    return self.send(b'{"accepted":true}',status=202)
                except (ValueError,TypeError,KeyError): return self.send(b'{"error":"invalid configuration"}',status=400)
            if self.path!='/api/metrics': return self.send(b'not found','text/plain',404)
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 1<=n<=2048: raise ValueError()
                d=json.loads(self.rfile.read(n)); ident=str(d['id'])
                if not ident.isalnum() or len(ident)>40: raise ValueError()
                row={'id':ident,'played_s':float(d['played_s']),'buffer_ahead_s':float(d['buffer_ahead_s']),'total_frames':int(d['total_frames']),'dropped_frames':int(d['dropped_frames']),'reconnects':int(d['reconnects']),'seen':time.time()}
                if any(not 0<=row[k]<1e9 for k in ('played_s','buffer_ahead_s','total_frames','dropped_frames','reconnects')): raise ValueError()
                row['source_ip']=self.client_address[0]; row['role']='PC' if self.client_address[0]==operator_ip else 'Remoto'
                feed=control.feed
                with feed.cv:
                    feed.clients={k:v for k,v in feed.clients.items() if time.time()-v['seen']<60}
                    if ident in feed.clients or len(feed.clients)<32: feed.clients[ident]=row
                return self.send(b'{"ok":true}')
            except (ValueError,TypeError,KeyError): return self.send(b'bad metrics','text/plain',400)
    return Handler

def start(port, token, control, bind='127.0.0.1', allowed=()):
    server=ThreadingHTTPServer((bind,port),make_handler(control,token,{bind,*allowed},bind)); server.daemon_threads=True; return server

class Pipeline:
    """One encoder/receiver generation; operator changes intentionally restart it."""
    def __init__(self, video, port, rate, fmt='1080p2997', preset='veryfast'):
        self.video=video; self.port=port; self.config={'bitrate_mbps':rate,'resolution':fmt,'preset':preset}
        self.feed=Feed(rate); self.generation=0; self.phase='starting'; self.error=None
        self.csrf=secrets.token_urlsafe(24); self.guard=threading.Lock(); self.tx=None; self.rx=None; self.worker=None; self.closed=False
    @staticmethod
    def validate(c):
        if not isinstance(c,dict) or set(c)!={'bitrate_mbps','resolution','preset'}: raise ValueError()
        if type(c['bitrate_mbps']) is not int or not 4<=c['bitrate_mbps']<=22: raise ValueError()
        if c['resolution'] not in FORMATS or c['preset'] not in ('ultrafast','veryfast','fast'): raise ValueError()
    def status(self):
        f=self.feed; status=f.status()
        phase=self.phase
        if phase=='starting' and f.seq>0 and not f.ended: phase='live'
        if f.ended and phase not in ('reconfiguring','error','stopped'): phase='error'
        status.update({'configuration':dict(self.config),'generation':self.generation,'phase':phase,'error':self.error or ('source ended' if phase=='error' else None),'codec':'H.264 / AAC','rate_control':'CBR'})
        return status
    @staticmethod
    def terminate(proc):
        if proc and proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=4)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
    def stop(self):
        # Close sender first, then receiver, then wake web clients. All clients reconnect.
        self.terminate(self.tx); self.terminate(self.rx); self.tx=self.rx=None
        with self.feed.cv: self.feed.ended=True; self.feed.cv.notify_all()
    def launch(self,c):
        self.validate(c); self.phase='starting'; self.error=None
        width,height,fps,gop,gop_seconds=FORMATS[c['resolution']]
        old=self.feed; new=Feed(c['bitrate_mbps'],gop_seconds)
        with old.cv: new.clients=dict(old.clients)
        self.feed=new; self.config=dict(c); self.generation+=1
        key=secrets.token_hex(20); opts=f'latency=600000&enforced_encryption=1&pbkeylen=32&passphrase={key}'
        url=f'srt://127.0.0.1:{self.port}?mode='; ff=['ffmpeg','-nostdin','-hide_banner','-loglevel','error']
        def drain(proc):
            for line in proc.stderr: print(line.decode(errors='replace').replace(key,'[REDACTED]').rstrip(),flush=True,file=__import__('sys').stderr)
        try:
            self.rx=subprocess.Popen(ff+['-i',url+'listener&'+opts,'-map','0:v:0','-map','0:a:0','-c','copy','-bsf:a','aac_adtstoasc','-movflags','+frag_keyframe+delay_moov+default_base_moof','-f','mp4','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            threading.Thread(target=drain,args=(self.rx,),daemon=True).start()
            threading.Thread(target=new.publish,args=(self.rx.stdout,),daemon=True).start()
            time.sleep(.8)
            if self.rx.poll() is not None: raise RuntimeError('SRT listener failed: check configured port')
            if self.video: inputs=['-re','-stream_loop','-1','-i',self.video]; mapping=['-map','0:v:0','-map','0:a:0']
            else: inputs=['-re','-f','lavfi','-i',f'testsrc2=size={width}x{height}:rate={fps}','-re','-f','lavfi','-i','sine=frequency=800:sample_rate=48000']; mapping=['-map','0:v:0','-map','1:a:0']
            rate=f"{c['bitrate_mbps']}M"; scale=f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1'
            self.tx=subprocess.Popen(ff+inputs+mapping+['-vf',scale,'-r',fps,'-fps_mode','cfr','-c:v','libx264','-profile:v','main','-level:v','4.2','-pix_fmt','yuv420p','-preset',c['preset'],'-tune','zerolatency','-g',str(gop),'-keyint_min',str(gop),'-sc_threshold','0','-bf','0','-b:v',rate,'-minrate',rate,'-maxrate',rate,'-bufsize',rate,'-x264-params','nal-hrd=cbr:force-cfr=1','-c:a','aac','-b:a','96k','-ar','48000','-ac','2','-f','mpegts',url+'caller&'+opts],stderr=subprocess.PIPE)
            threading.Thread(target=drain,args=(self.tx,),daemon=True).start()
        except Exception as exc:
            self.error=str(exc).replace(key,'[REDACTED]'); self.phase='error'; self.stop(); raise
    def change(self,c):
        if self.closed or not self.guard.acquire(blocking=False): return False
        if c==self.config and not self.feed.ended:
            self.guard.release(); return True
        self.phase='reconfiguring'
        def task():
            try:
                self.stop()
                if not self.closed: self.launch(c)
            except Exception as exc: self.phase='error'; self.error=str(exc)
            finally: self.guard.release()
        self.worker=threading.Thread(target=task,daemon=True); self.worker.start(); return True
    def close(self):
        self.closed=True
        with self.guard: self.stop(); self.phase='stopped'

def main():
    p=argparse.ArgumentParser(); p.add_argument('video',nargs='?',help='MP4 local, omit for test pattern'); p.add_argument('--port',type=int,default=8765); p.add_argument('--srt-port',type=int,default=19000); p.add_argument('--bind',default='127.0.0.1',help='IPv4 LAN address for router WireGuard'); p.add_argument('--allow',action='append',default=[],help='exact authorized source IPv4; repeat if needed'); p.add_argument('--bitrate-mbps',type=int,choices=range(4,23),default=4,metavar='4..22'); p.add_argument('--format',choices=FORMATS,default='1080p2997'); p.add_argument('--preset',choices=('ultrafast','veryfast','fast'),default='veryfast'); a=p.parse_args()
    private_nets=[ipaddress.IPv4Network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','100.64.0.0/10')]
    try:
        for address in [a.bind,*a.allow]:
            ip=ipaddress.IPv4Address(address)
            if address!='127.0.0.1' and not any(ip in n for n in private_nets): raise ValueError()
    except ValueError: p.error('Only exact private IPv4 addresses are accepted')
    if a.bind!='127.0.0.1' and not a.allow: p.error('LAN binding requires at least one --allow source IPv4')
    if a.video and not pathlib.Path(a.video).is_file(): p.error('video not found')
    token=os.environ.get('FREDO_TEST_PASSWORD') or secrets.token_urlsafe(18)
    control=Pipeline(a.video,a.srt_port,a.bitrate_mbps,a.format,a.preset)
    server=start(a.port,token,control,a.bind,a.allow)
    try:
        control.launch(control.config)
        print(f'Fredo ST: http://{a.bind}:{a.port}/\nUser: fredo\nSession password: {token}\nPanel: http://{a.bind}:{a.port}/operator',flush=True)
        server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        server.server_close(); control.close()
if __name__=='__main__': main()
