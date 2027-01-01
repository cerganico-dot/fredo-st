"""Deployment launcher using the same generic multiroute media and control engine."""
import argparse, hashlib, hmac, json, os, pathlib, secrets, shutil, subprocess, sys, threading, time, webbrowser
from node import validate
from control import Control, server, private
from field import run_nodes, preflight, emit
ROOT=pathlib.Path(__file__).resolve().parent

def write_secret(path,obj):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as f:json.dump(obj,f,indent=2)

def setup(manifest,controller,port,directory,session_seed=None):
    m=validate(manifest);directory=pathlib.Path(directory);directory.mkdir(parents=True,exist_ok=False)
    # CI can derive identical ephemeral profiles on two authenticated runners.
    # Normal operator setup still uses random independent per-route secrets.
    if session_seed is not None and (not isinstance(session_seed,bytes) or len(session_seed)<20):
        raise ValueError('invalid private session seed')
    def secret(label,size):
        return secrets.token_hex(size) if session_seed is None else hmac.new(session_seed,label.encode(),hashlib.sha256).hexdigest()[:size*2]
    keys={r['key_env']:secret('route:'+r['key_env'],20) for r in m['routes']}
    tokens={n:secret('node:'+n,24) for n in m['nodes']}
    password=secret('operator',24);url=f'http://{m["nodes"][controller]}:{port}'
    for n in m['nodes']:
        cfg={'manifest':m,'node':n,'control_url':url,'token':tokens[n],
             'keys':{r['key_env']:keys[r['key_env']] for r in m['routes'] if n in (r['from'],r['to'])}}
        if n==controller:cfg['controller']={'tokens':tokens,'password':password,'port':port}
        write_secret(directory/f'{n}.json',cfg)
    return directory

def probe_video(path):
    if not path.is_file():raise SystemExit('No existe el video indicado.')
    try:
        result=subprocess.run(['ffprobe','-v','error','-show_entries','stream=codec_type:format=duration','-of','json',str(path)],capture_output=True,text=True,timeout=20,check=True)
        info=json.loads(result.stdout)
        kinds={s.get('codec_type') for s in info.get('streams',[])}
        if 'video' not in kinds:raise ValueError('no video')
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        raise SystemExit('No se pudo verificar una pista de video con FFprobe.') from exc
    return 'audio' in kinds

def run(configs,duration,work,video=None,preview=False,browser=False,audit_reference=False):
    preflight();cfgs=[json.loads(pathlib.Path(c).read_text()) for c in configs]
    m=cfgs[0]['manifest'];names=[c['node'] for c in cfgs];tokens={c['node']:c['token'] for c in cfgs};url=cfgs[0]['control_url']
    if any(c['manifest']!=m or c['control_url']!=url for c in cfgs):raise ValueError('Los nodos deben usar la misma sesion.')
    for c in cfgs:os.environ.update(c['keys'])
    if video:
        path=pathlib.Path(video).resolve()
        has_audio=probe_video(path)
        # Only the local chosen MAIN source is overridden; the route remains unchanged.
        for r in m['routes']:
            if r['from'] in names and r['role']=='MAIN':
                r.update(source='file',path=str(path),source_audio=has_audio,audit_reference=audit_reference)
        print('Fuente MAIN: archivo verificado; audio original' if has_audio else 'Fuente MAIN: archivo verificado; se genera silencio estéreo',flush=True)
    elif audit_reference:
        raise SystemExit('--audit-reference requiere --video explícito.')
    else:
        print('Fuente: patrón de laboratorio (sin archivo).',flush=True)
    work=pathlib.Path(work);work.mkdir(parents=True,exist_ok=False);web=None;players=[];ctl=None
    try:
        for c in cfgs:
            if 'controller' in c:
                x=c['controller'];ctl=Control(m,work/'desired.json',x['password'],x['tokens'])
                web=server(ctl,m['nodes'][c['node']],x['port'])
                threading.Thread(target=web.serve_forever,daemon=True).start()
                print(f'Panel: {url}\nUsuario: operator\nClave de sesion: {x["password"]}',flush=True)
                if browser:webbrowser.open(url)
        for r in m['routes']:
            if r['to'] in names and r.get('preview_port'):
                port=r['preview_port'];print(f'Preview local {r["id"]}: udp://127.0.0.1:{port}',flush=True)
                if preview and shutil.which('ffplay'):
                    players.append(subprocess.Popen(['ffplay','-hide_banner','-loglevel','warning','-fflags','nobuffer','-flags','low_delay','-probesize','500000','-analyzeduration','500000','-window_title','Fredo ST | '+r['id'],f'udp://127.0.0.1:{port}?fifo_size=100000&overrun_nonfatal=1'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
                elif preview: print('ffplay no disponible. Usa VLC local o abre la captura TS.',flush=True)
        print(f'Nodos: {", ".join(names)} | Salida: {work} | Ctrl+C para detener.',flush=True)
        peak=0;since=None;longest=0;last=0.
        def tick():
            nonlocal peak,since,longest,last
            if not ctl:return
            state=ctl.state();now=time.monotonic()
            count=sum(r['tx']['state']=='flowing' and r['rx']['state']=='flowing' for r in state['routes'])
            peak=max(peak,count)
            if count==len(state['routes']):
                if since is None:since=now
                longest=max(longest,now-since)
            else:since=None
            emit(work/'report.json',{'routes_configured':len(state['routes']),'peak_simultaneous_routes':peak,'longest_all_flowing_s':round(longest,1),'state':state})
            if now-last>=5:print(f'SRT TX/RX: {count}/{len(state["routes"])} | continuo: {longest:.1f}s',flush=True);last=now
        run_nodes(m,names,work,tokens,url,duration,tick)
    finally:
        for p in players:
            if p.poll() is None:p.terminate()
        if web:web.shutdown();web.server_close()

def main():
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='cmd',required=True)
    common=argparse.ArgumentParser(add_help=False)
    common.add_argument('--seconds',type=int,default=600)
    common.add_argument('--video')
    common.add_argument('--audit-reference',action='store_true',help='Guarda referencia codificada TX (consume espacio adicional).')
    common.add_argument('--preview',action='store_true')
    common.add_argument('--browser',action='store_true')
    common.add_argument('--workdir')
    d=sub.add_parser('demo',parents=[common]);d.add_argument('--port',type=int,default=8780);d.add_argument('--srt-port',type=int,default=23101);d.add_argument('--preview-port',type=int,default=12345)
    s=sub.add_parser('setup');s.add_argument('--manifest');s.add_argument('--core-ip',default='192.168.1.161');s.add_argument('--edge-ip');s.add_argument('--controller',default='CORE_A');s.add_argument('--port',type=int,default=8780);s.add_argument('--out',required=True)
    r=sub.add_parser('run',parents=[common]);r.add_argument('--config',required=True,nargs='+')
    a=p.parse_args()
    if a.cmd=='setup':
        if a.manifest:m=json.loads(pathlib.Path(a.manifest).read_text())
        else:
            if not a.edge_ip:p.error('--edge-ip requerido')
            m=json.loads((ROOT/'one.json').read_text());m['nodes']={'EDGE':a.edge_ip,'CORE_A':a.core_ip}
        if a.controller not in m['nodes']:p.error('controller no existe')
        setup(m,a.controller,a.port,a.out);print('Perfiles privados generados. Copia a cada nodo solo su JSON. No compartas claves.');return
    if not 10<=a.seconds<=600:p.error('10-600 segundos')
    work=pathlib.Path(a.workdir or ROOT/('run-'+time.strftime('%Y%m%d-%H%M%S')))
    if a.cmd=='demo':
        m=json.loads((ROOT/'one.json').read_text());m['routes'][0].update(port=a.srt_port,preview_port=a.preview_port)
        directory=setup(m,'CORE_A',a.port,work.parent/(work.name+'-session'))
        run([directory/'CORE_A.json',directory/'EDGE.json'],a.seconds,work,a.video,a.preview,a.browser,a.audit_reference)
    else:run(a.config,a.seconds,work,a.video,a.preview,a.browser,a.audit_reference)
if __name__=='__main__':main()
