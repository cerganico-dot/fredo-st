"""Fredo ST prototype: encrypted local SRT ingest, Web MSE fan-out over private HTTPS."""
import argparse, base64, collections, getpass, ipaddress, json, os, pathlib, secrets, struct, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT=pathlib.Path(__file__).resolve().parent
MAX_BOX=16*1024*1024
class Feed:
    def __init__(self, target_mbps=4):
        self.target_mbps=target_mbps; self.rate_samples=collections.deque(maxlen=20)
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
            # Fixed 15-frame GOP at 30 fps, one fMP4 fragment per GOP; exclude first fragment.
            rate=round(sum(n for _,n in samples[1:])*8/((len(samples)-1)*0.5)/1e6,2) if len(samples)>=3 and not self.ended else None
            return {'target_video_mbps':self.target_mbps,'generated_payload_mbps':rate,'service':'Fredo ST','protocol':'SRT → fragmented MP4/MSE','fragments':self.seq,'source_ended':self.ended,'receivers':[{**v,'age_s':round(now-v['seen'],1)} for v in self.clients.values() if now-v['seen']<15]}

def make_handler(feed, token, allowed):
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
            if self.path=='/api/status': return self.send(json.dumps(feed.status()).encode())
            if self.path!='/live': return self.send(b'not found','text/plain',404)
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
            if self.path!='/api/metrics': return self.send(b'not found','text/plain',404)
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 1<=n<=2048: raise ValueError()
                d=json.loads(self.rfile.read(n)); ident=str(d['id'])
                if not ident.isalnum() or len(ident)>40: raise ValueError()
                row={'id':ident,'played_s':float(d['played_s']),'buffer_ahead_s':float(d['buffer_ahead_s']),'total_frames':int(d['total_frames']),'dropped_frames':int(d['dropped_frames']),'reconnects':int(d['reconnects']),'seen':time.time()}
                if any(not 0<=row[k]<1e9 for k in ('played_s','buffer_ahead_s','total_frames','dropped_frames','reconnects')): raise ValueError()
                with feed.cv:
                    feed.clients={k:v for k,v in feed.clients.items() if time.time()-v['seen']<60}
                    if ident in feed.clients or len(feed.clients)<32: feed.clients[ident]=row
                return self.send(b'{"ok":true}')
            except (ValueError,TypeError,KeyError): return self.send(b'bad metrics','text/plain',400)
    return Handler

def start(port, token, feed, bind='127.0.0.1', allowed=()):
    server=ThreadingHTTPServer((bind,port),make_handler(feed,token,{bind,*allowed})); server.daemon_threads=True; return server

def main():
    p=argparse.ArgumentParser(); p.add_argument('video',nargs='?',help='MP4 local, omit for test pattern'); p.add_argument('--port',type=int,default=8765); p.add_argument('--srt-port',type=int,default=19000); p.add_argument('--bind',default='127.0.0.1',help='IPv4 LAN address for router WireGuard'); p.add_argument('--allow',action='append',default=[],help='exact authorized source IPv4; repeat if needed'); p.add_argument('--bitrate-mbps',type=int,choices=range(4,23),default=4,metavar='4..22'); a=p.parse_args()
    private_nets=[ipaddress.IPv4Network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','100.64.0.0/10')]
    try:
        for address in [a.bind,*a.allow]:
            ip=ipaddress.IPv4Address(address)
            if address!='127.0.0.1' and not any(ip in n for n in private_nets): raise ValueError()
    except ValueError: p.error('Only exact private IPv4 addresses are accepted')
    if a.bind!='127.0.0.1' and not a.allow: p.error('LAN binding requires at least one --allow source IPv4')
    if a.video and not pathlib.Path(a.video).is_file(): p.error('video not found')
    token=os.environ.get('FREDO_TEST_PASSWORD') or secrets.token_urlsafe(18); key=secrets.token_hex(20)
    opts=f'latency=600000&enforced_encryption=1&pbkeylen=32&passphrase={key}'
    url=f'srt://127.0.0.1:{a.srt_port}?mode='
    ff=['ffmpeg','-nostdin','-hide_banner','-loglevel','error']
    feed=Feed(a.bitrate_mbps); server=start(a.port,token,feed,a.bind,a.allow); tx=None
    rx=subprocess.Popen(ff+['-i',url+'listener&'+opts,'-map','0:v:0','-map','0:a:0','-c','copy','-bsf:a','aac_adtstoasc','-movflags','+frag_keyframe+delay_moov+default_base_moof','-f','mp4','pipe:1'],stdout=subprocess.PIPE)
    threading.Thread(target=feed.publish,args=(rx.stdout,),daemon=True).start()
    try:
        time.sleep(0.8)
        if rx.poll() is not None: raise RuntimeError('SRT listener failed. Try another --srt-port.')
        if a.video: inputs=['-re','-stream_loop','-1','-i',a.video]; mapping=['-map','0:v:0','-map','0:a:0']
        else: inputs=['-re','-f','lavfi','-i','testsrc2=size=1280x720:rate=30','-re','-f','lavfi','-i','sine=frequency=800:sample_rate=48000']; mapping=['-map','0:v:0','-map','1:a:0']
        tx=subprocess.Popen(ff+inputs+mapping+['-vf','scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1','-r','30','-c:v','libx264','-profile:v','main','-level:v','4.1','-pix_fmt','yuv420p','-preset','veryfast','-tune','zerolatency','-g','15','-keyint_min','15','-sc_threshold','0','-bf','0','-b:v',f'{a.bitrate_mbps}M','-minrate',f'{a.bitrate_mbps}M','-maxrate',f'{a.bitrate_mbps}M','-bufsize',f'{a.bitrate_mbps}M','-x264-params','nal-hrd=cbr:force-cfr=1','-c:a','aac','-b:a','96k','-ar','48000','-ac','2','-f','mpegts',url+'caller&'+opts])
        print(f'Fredo ST: http://{a.bind}:{a.port}/\nUser: fredo\nSession password: {token}\nTarget video: {a.bitrate_mbps} Mbps (CBR). Private network only: never forward this HTTP port to the internet.',flush=True)
        server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        server.server_close()
        for proc in (tx,rx):
            if proc and proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=4)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait()
if __name__=='__main__': main()
