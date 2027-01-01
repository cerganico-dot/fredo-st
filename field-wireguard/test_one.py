"""Production-shaped distinct Edge/Core processes; real SRT, preview and capture."""
import json,os,pathlib,signal,subprocess,sys,tempfile,time, urllib.request,base64
from deploy import setup
ROOT=pathlib.Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as tmp:
    root=pathlib.Path(tmp);m=json.loads((ROOT/'one.json').read_text())
    m['nodes']['EDGE']='127.0.0.2';m['routes'][0].update(port=23401,preview_port=23402)
    profiles=setup(m,'CORE_A',28780,root/'profiles')
    cfg=json.loads((profiles/'CORE_A.json').read_text());auth='Basic '+base64.b64encode(('operator:'+cfg['controller']['password']).encode()).decode()
    children=[]
    def stop(p):
        if p.poll() is None:
            p.send_signal(signal.SIGINT)
            try:p.wait(timeout=7)
            except subprocess.TimeoutExpired:p.kill();p.wait()
    try:
        for role in ('CORE_A','EDGE'):
            log=(root/(role+'.log')).open('w')
            p=subprocess.Popen([sys.executable,str(ROOT/'deploy.py'),'run','--config',str(profiles/(role+'.json')),'--seconds','45','--workdir',str(root/role)],stdout=log,stderr=log);children.append(p)
        preview=subprocess.Popen(['ffmpeg','-hide_banner','-loglevel','error','-y','-i','udp://127.0.0.1:23402?fifo_size=100000&overrun_nonfatal=1','-map','0:v:0','-map','0:a:0','-t','3','-c','copy',str(root/'preview.ts')],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        deadline=time.monotonic()+35
        while time.monotonic()<deadline:
            report=root/'CORE_A'/'report.json'
            if report.exists():
                state=json.loads(report.read_text())
                if state['longest_all_flowing_s']>=5 and preview.poll()==0:break
            if any(p.poll() is not None for p in children):raise AssertionError('node exited')
            time.sleep(.3)
        else:raise AssertionError('route not sustained or preview not delivered')
        with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:28780/api/state',headers={'Authorization':auth}),timeout=4) as res:
            s=json.load(res)
        assert len(s['routes'])==1 and s['routes'][0]['tx']['state']=='flowing' and s['routes'][0]['rx']['state']=='flowing'
        for p in reversed(children):stop(p)
        def check(path):
            probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-count_frames','-of','json',str(path)]))
            v=next(s for s in probe['streams'] if s['codec_type']=='video');a=next(s for s in probe['streams'] if s['codec_type']=='audio')
            assert (v['width'],v['height'],v['r_frame_rate'],v['codec_name'])==(1920,1080,'30000/1001','h264')
            assert a['codec_name']=='aac' and int(v['nb_read_frames'])>=60
            subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(path),'-t','2','-f','null','-'],check=True,timeout=15)
            return {'video_frames':int(v['nb_read_frames']),'audio_frames':int(a['nb_read_frames']),'format':'1080p29.97'}
        cap=max((root/'CORE_A'/'CORE_A'/'match1-main').glob('capture-*.ts'),key=lambda p:p.stat().st_size)
        print(json.dumps({'scope':'two independent processes, same physical host, real SRT and local UDP preview','route':'MAIN','simultaneous_s':state['longest_all_flowing_s'],'capture':check(cap),'preview':check(root/'preview.ts'),'passed':True},indent=2))
    finally:
        if 'preview' in locals():stop(preview)
        for p in reversed(children):stop(p)
