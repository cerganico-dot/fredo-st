"""Fredo ST Core/Edge SRT node. Each route is independently supervised."""
import argparse, ipaddress, json, os, pathlib, re, subprocess, threading, time

FORMATS={'1080p2997':(1920,1080,'30000/1001',15),'1080p30':(1920,1080,'30',15),'1080p50':(1920,1080,'50',25),'1080p5994':(1920,1080,'60000/1001',30),'1080p60':(1920,1080,'60',30),'720p30':(1280,720,'30',15)}
NAME=re.compile(r'^[A-Za-z0-9_-]{1,64}$')
PRIVATE=[ipaddress.ip_network(x) for x in ('127.0.0.0/8','10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','100.64.0.0/10')]
def validate(m):
    nodes=m['nodes']; routes=m['routes']; ids=set(); endpoints=set(); keys=set(); preview_endpoints=set()
    if not isinstance(nodes,dict) or not 1<=len(nodes)<=32 or not isinstance(routes,list) or not 1<=len(routes)<=64: raise ValueError('invalid node/route count')
    for name,host in nodes.items():
        if not NAME.fullmatch(name) or not any(ipaddress.IPv4Address(host) in n for n in PRIVATE):raise ValueError('only private IPv4 node endpoints')
    for r in routes:
        rid=r['id']; event=r['event']; src=r['from']; dst=r['to']; port=r['port']; env=r['key_env']; kind=r['kind']
        if not NAME.fullmatch(rid) or not NAME.fullmatch(event) or not NAME.fullmatch(env) or rid in ids or env in keys:raise ValueError('duplicate or invalid route/key id')
        listen=r.get('listen_on',dst)
        if listen not in (src,dst):raise ValueError('invalid listener node')
        if src==dst or src not in nodes or dst not in nodes or type(port) is not int or not 1024<=port<=65535 or (nodes[listen],port) in endpoints:raise ValueError('invalid or duplicate route endpoint')
        if kind not in ('av','audio') or r['role'] not in ('MAIN','BUP','RETURN','IFB','INTERCOM','AUX'):raise ValueError('invalid route type')
        if type(r['latency_ms']) is not int or not 200<=r['latency_ms']<=2000:raise ValueError('invalid SRT latency')
        if kind=='av' and (r['format'] not in FORMATS or type(r['bitrate_mbps']) is not int or not 4<=r['bitrate_mbps']<=22):raise ValueError('invalid video profile')
        if 'preview_port' in r:
            pp=r['preview_port']
            if kind!='av' or type(pp) is not int or not 1024<=pp<=65535 or (nodes[dst],pp) in preview_endpoints:raise ValueError('invalid preview port')
            preview_endpoints.add((nodes[dst],pp))
        if r.get('source','pattern') not in ('pattern','file'):raise ValueError('invalid source')
        if r.get('source')=='file' and not isinstance(r.get('path'),str):raise ValueError('missing file path')
        if not 200<=int(r.get('tone_hz',800))<=1800:raise ValueError('invalid test tone')
        ids.add(rid);endpoints.add((nodes[listen],port));keys.add(env)
    return m

class Route:
    def __init__(self,node,r,side,folder):
        self.node=node;self.r=dict(r);self.side=side;self.remote_enabled=True;self.folder=folder; self.folder.mkdir(parents=True,exist_ok=True)
        self.proc=None;self.generation=0;self.retries=0;self.next_start=0.;self.progress={};self.last_progress=0.;self.lock=threading.Lock();self.state='idle';self.stopping=False
        self.key=os.environ.get(r['key_env'],'')
        if not re.fullmatch(r'[A-Za-z0-9_-]{10,79}',self.key):raise ValueError('missing or malformed route secret for '+r['id'])
    def command(self):
        r=self.r;listen=r.get('listen_on',r['to']);host=self.node.manifest['nodes'][listen];lat=r['latency_ms']*1000
        url=f'srt://{host}:{r["port"]}?mode={"listener" if self.node.name==listen else "caller"}&latency={lat}&enforced_encryption=1&pbkeylen=32&passphrase={self.key}&timeout=5000000'
        ff=['ffmpeg','-hide_banner','-nostdin','-loglevel','error','-stats_period','0.5','-progress','pipe:1']
        if self.side=='rx':
            path=self.folder/f'capture-{self.generation:04d}.ts'
            mapping=['-map','0:a:0']+(['-map','0:v:0'] if r['kind']=='av' else [])
            cmd=ff+['-y','-i',url]+mapping+['-c','copy','-f','mpegts',str(path)]
            if r.get('preview_port'):
                cmd+=mapping+['-c','copy','-flush_packets','1','-f','mpegts',f"udp://127.0.0.1:{r['preview_port']}?pkt_size=1316"]
            return cmd
        tone=int(r.get('tone_hz',800));kind=r['kind'];source=r.get('source','pattern')
        if source=='file':
            inp=['-re','-stream_loop','-1','-i',r['path']]
            if r.get('source_audio',True):
                mapping=['-map','0:a:0']
            else:
                inp+=['-re','-f','lavfi','-i','anullsrc=r=48000:cl=stereo']
                mapping=['-map','1:a:0']
            if kind=='av':mapping+=['-map','0:v:0']
        elif kind=='av':
            w,h,fps,gop=FORMATS[r['format']];inp=['-re','-f','lavfi','-i',f'testsrc2=size={w}x{h}:rate={fps}','-re','-f','lavfi','-i',f'sine=frequency={tone}:sample_rate=48000'];mapping=['-map','0:v:0','-map','1:a:0']
        else:inp=['-re','-f','lavfi','-i',f'sine=frequency={tone}:sample_rate=48000'];mapping=['-map','0:a:0']
        enc=[]
        if kind=='av':
            w,h,fps,gop=FORMATS[r['format']];rate=f'{r["bitrate_mbps"]}M';enc=['-vf',f'scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1','-r',fps,'-fps_mode','cfr','-c:v','libx264','-threads','2','-profile:v','main','-level:v','4.2','-pix_fmt','yuv420p','-preset','ultrafast','-tune','zerolatency','-g',str(gop),'-keyint_min',str(gop),'-sc_threshold','0','-bf','0','-b:v',rate,'-minrate',rate,'-maxrate',rate,'-bufsize',rate,'-x264-params','nal-hrd=cbr:force-cfr=1']
        output=['-f','mpegts',url]
        if r.get('audit_reference',False):
            reference=(self.folder/f'reference-{self.generation:04d}.ts').resolve().as_posix()
            if any(c in reference for c in "|[]'\\"):raise ValueError('unsupported reference path characters')
            output=['-f','tee',f'[f=mpegts]{reference}|[f=mpegts]{url}']
        return ff+inp+mapping+enc+['-c:a','aac','-b:a','96k','-ar','48000','-ac','1' if kind=='audio' else '2']+output
    def start(self):
        self.generation+=1;self.progress={};self.last_progress=0.;self.state='connecting';self.started=time.monotonic()
        self.proc=subprocess.Popen(self.command(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
        proc=self.proc;generation=self.generation
        def read_progress():
            pending={}
            for line in proc.stdout:
                k,sep,v=line.strip().partition('=')
                if not sep:continue
                pending[k]=v
                if k=='progress':
                    with self.lock:
                        if generation==self.generation:self.progress=pending.copy();self.last_progress=time.monotonic()
                    pending={}
        def drain():
            # No raw args or unredacted key are persisted.
            with (self.folder/'errors.log').open('a',encoding='utf-8') as f:
                for line in proc.stderr:f.write(line.replace(self.key,'[REDACTED]'));f.flush()
        threading.Thread(target=read_progress,daemon=True).start();threading.Thread(target=drain,daemon=True).start()
    def halt(self):
        p=self.proc
        if p and p.poll() is None:
            p.terminate()
            try:p.wait(timeout=2)
            except subprocess.TimeoutExpired:p.kill();p.wait()
        self.proc=None
    def tick(self):
        if (self.folder/'stop').exists() or not self.remote_enabled:
            if self.proc:self.halt()
            self.state='disabled';return
        if self.proc and self.proc.poll() is not None:
            self.proc=None;self.retries+=1;self.next_start=time.monotonic()+1;self.state='retrying'
        if self.proc is None and time.monotonic()>=self.next_start:
            try:self.start()
            except OSError:self.retries+=1;self.next_start=time.monotonic()+2;self.state='retrying'
        if self.proc and self.proc.poll() is None:
            with self.lock: t=self.last_progress;pos=self.progress.get('out_time_us','0')
            try: flowing=int(pos)>0 and time.monotonic()-t<4
            except ValueError:flowing=False
            self.state='flowing' if flowing else 'connecting' if time.monotonic()-self.started<8 else 'stalled'
            if self.state=='stalled' and time.monotonic()-max(self.started,t)>12:
                self.halt();self.retries+=1;self.state='retrying';self.next_start=time.monotonic()+1
    def apply(self,desired):
        if self.side!='tx':return
        enable=desired['enabled']; cfg=(desired.get('format'),desired.get('bitrate_mbps'))
        current=(self.r.get('format'),self.r.get('bitrate_mbps'))
        self.remote_enabled=enable
        if self.r['kind']=='av' and cfg!=current:
            if cfg[0] not in FORMATS or type(cfg[1]) is not int or not 4<=cfg[1]<=22:raise ValueError('bad desired profile')
            self.halt();self.r['format'],self.r['bitrate_mbps']=cfg;self.next_start=0.;self.state='reconfiguring'
    def report(self):
        with self.lock: p=dict(self.progress);age=round(time.monotonic()-self.last_progress,2) if self.last_progress else None
        return {'id':self.r['id'],'event':self.r['event'],'role':self.r['role'],'side':self.side,'state':self.state,'generation':self.generation,'restarts':self.retries,'out_time_us':p.get('out_time_us'),'frames':p.get('frame'),'bitrate_reported':p.get('bitrate'),'progress_age_s':age,'format':self.r.get('format'),'target_mbps':self.r.get('bitrate_mbps')}

class Node:
    def __init__(self,m,name,work):
        self.manifest=validate(m);self.name=name;self.work=pathlib.Path(work);self.work.mkdir(parents=True,exist_ok=True);self.routes=[]
        if name not in m['nodes']:raise ValueError('node not in manifest')
        for r in m['routes']:
            side='rx' if r['to']==name else 'tx' if r['from']==name else None
            if side:self.routes.append(Route(self,r,side,self.work/r['id']))
    def tick(self):
        for route in sorted(self.routes,key=lambda x:x.side!='rx'):route.tick()
        stat={'node':self.name,'timestamp':time.time(),'routes':[r.report() for r in self.routes]}
        tmp=self.work/'status.tmp';tmp.write_text(json.dumps(stat,indent=2));tmp.replace(self.work/'status.json');return stat
    def apply(self,desired):
        for r in self.routes:
            if r.side=='tx' and r.r['id'] in desired:r.apply(desired[r.r['id']])
    def close(self):
        for r in self.routes:r.halt()

def main():
    p=argparse.ArgumentParser();p.add_argument('--manifest',required=True);p.add_argument('--node',required=True);p.add_argument('--workdir',required=True);p.add_argument('--duration',type=float,default=60);p.add_argument('--control-url',default='');a=p.parse_args()
    if not 1<=a.duration<=600:p.error('capture trial must be 1 to 600 seconds')
    n=Node(json.loads(pathlib.Path(a.manifest).read_text()),a.node,a.workdir);start=time.monotonic(); next_poll=0.
    bridge=None
    if a.control_url:
        from control import NodeBridge
        bridge=NodeBridge(a.control_url,a.node,os.environ.get('FREDO_CONTROL_TOKEN',''))
    try:
        while time.monotonic()-start<a.duration:
            status=n.tick()
            if bridge:
                desired=bridge.take()
                if desired is not None:n.apply(desired)
                if time.monotonic()>=next_poll:bridge.submit(status);next_poll=time.monotonic()+1
            time.sleep(.25)
    except KeyboardInterrupt:pass
    finally:n.close()
if __name__=='__main__':main()
