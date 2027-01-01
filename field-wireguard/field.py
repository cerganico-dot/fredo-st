"""Two physical sites trial: PC CORE A/B, Android EDGE over private VPN."""
import argparse, io, json, os, pathlib, secrets, shutil, subprocess, threading, time, zipfile
from node import Node,validate
from control import Control,NodeBridge,server,private
ROOT=pathlib.Path(__file__).resolve().parent
def preflight():
    if not shutil.which('ffmpeg'):raise SystemExit('FFmpeg no instalado o no disponible en PATH.')
    for opt, required in [('-protocols','srt'),('-encoders','libx264')]:
        result=subprocess.run(['ffmpeg','-hide_banner',opt],capture_output=True,text=True)
        if result.returncode or required not in result.stdout:raise SystemExit('FFmpeg no incluye '+required)
def emit(path,obj):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(obj,indent=2));tmp.replace(path)
def run_nodes(manifest, names, work, tokens, url, seconds, on_tick=None):
    nodes=[]; bridges={}; start=time.monotonic(); next_poll=0.
    try:
        for name in names:
            node=Node(manifest,name,work/name);nodes.append(node);bridges[name]=NodeBridge(url,name,tokens[name])
        while time.monotonic()-start<seconds:
            poll=time.monotonic()>=next_poll
            if poll:next_poll=time.monotonic()+1
            for n in nodes:
                b=bridges[n.name];d=b.take()
                if d is not None:n.apply(d)
                stat=n.tick()
                if poll:b.submit(stat)
            if poll and on_tick:on_tick()
            time.sleep(.25)
    except KeyboardInterrupt:pass
    finally:
        for n in nodes:n.close()
def pc(a):
    if not private(a.pc_ip) or not private(a.android_ip):raise SystemExit('Solo IP privadas.')
    work=ROOT/('field-'+time.strftime('%Y%m%d-%H%M%S'));work.mkdir()
    m=json.loads((ROOT/'sample.json').read_text());m['nodes']={'EDGE':a.android_ip,'CORE_A':a.pc_ip,'CORE_B':a.pc_ip}
    for r in m['routes']:
        if r['kind']=='av':r['format']=a.profile
    validate(m)
    keys={r['key_env']:secrets.token_hex(20) for r in m['routes']};os.environ.update(keys)
    tokens={n:secrets.token_hex(24) for n in m['nodes']};password=secrets.token_urlsafe(24);pair=secrets.token_urlsafe(24)
    url=f'http://{a.pc_ip}:{a.port}'
    edge={'manifest':m,'keys':keys,'token':tokens['EDGE'],'url':url,'seconds':a.seconds}
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w',zipfile.ZIP_DEFLATED) as z:
        for n in ('node.py','control.py','field.py'):z.write(ROOT/n,n)
        z.writestr('edge-session.json',json.dumps(edge))
    ctl=Control(m,work/'desired.json',password,tokens)
    web=server(ctl,a.pc_ip,a.port,{'token':pair,'bytes':b.getvalue(),'expires':time.monotonic()+a.seconds})
    t=threading.Thread(target=web.serve_forever,daemon=True);t.start()
    print('\nFREDO ST - PRUEBA DOS EQUIPOS / 6 rutas',flush=True)
    print('Panel:',url,'| Usuario: operator | Clave:',password,flush=True)
    print('Android: Wi-Fi apagado, datos 5G y VPN WireGuard conectada.',flush=True)
    print('En Termux, con python ffmpeg curl unzip instalados, pega esta linea COMPLETA:',flush=True)
    print(f'mkdir -p ~/fredo-field && cd ~/fredo-field && umask 077 && curl --fail --silent --show-error "{url}/pair/{pair}" -o edge.zip && unzip -o edge.zip && rm edge.zip && python field.py android',flush=True)
    print('No compartas esa linea: contiene el token temporal.',flush=True)
    print('Salida:',work,'| Ctrl+C para terminar. Duracion:',a.seconds,flush=True)
    maxpos={};all_seen=False;both_since=None;best=0;flow_seconds=0.;last_echo=0.
    def tick():
        nonlocal all_seen,both_since,best,flow_seconds,last_echo
        state=ctl.state();now=time.monotonic()
        for r in state['routes']:
            for side in ('tx','rx'):
                try:pos=int(r[side].get('out_time_us') or 0)
                except (ValueError,TypeError):pos=0
                key=r['id']+':'+side;maxpos[key]=max(maxpos.get(key,0),pos)
        count=sum(r['tx']['state']=='flowing' and r['rx']['state']=='flowing' for r in state['routes']);best=max(best,count)
        if count==6:
            all_seen=True
            if both_since is None:both_since=now
            flow_seconds=max(flow_seconds,now-both_since)
        else:both_since=None
        report={'scope':'PC CORE_A/B + Android EDGE; separate hardware/network to be confirmed by operator','all_six_observed_flowing':all_seen,'maximum_simultaneous_routes':best,'longest_observed_all_six_flow_s':round(flow_seconds,1),'max_media_position_us':maxpos,'state':state}
        emit(work/'field-report.json',report)
        if now-last_echo>5:
            print(f'Rutas TX/RX activas: {count}/6 | EDGE peer: {state["nodes"]["EDGE"]["peer"]} | maximo continuo 6/6: {flow_seconds:.1f}s',flush=True);last_echo=now
    try:run_nodes(m,['CORE_A','CORE_B'],work,tokens,url,a.seconds,tick)
    finally:web.shutdown();web.server_close();print('Reporte:',work/'field-report.json',flush=True)
def android(a):
    path=ROOT/'edge-session.json';session=json.loads(path.read_text());os.environ.update(session['keys']);work=ROOT/('edge-'+time.strftime('%Y%m%d-%H%M%S'))
    print('EDGE Android - conectando seis rutas. Ctrl+C para detener.',flush=True)
    run_nodes(session['manifest'],['EDGE'],work,{'EDGE':session['token']},session['url'],session['seconds'],lambda:print('EDGE activo; estado:',work/'EDGE'/'status.json',flush=True))
def main():
    p=argparse.ArgumentParser();p.add_argument('role',choices=['pc','android']);p.add_argument('--pc-ip',default='192.168.1.161');p.add_argument('--android-ip',default='10.6.0.2');p.add_argument('--port',type=int,default=8765);p.add_argument('--seconds',type=int,default=600);p.add_argument('--profile',choices=['720p30','1080p2997','1080p30','1080p50','1080p5994','1080p60'],default='1080p2997');a=p.parse_args()
    if not 30<=a.seconds<=600:p.error('30-600 segundos')
    preflight();(pc if a.role=='pc' else android)(a)
if __name__=='__main__':main()
