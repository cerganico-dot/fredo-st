import array, json, os, pathlib, secrets, subprocess, tempfile,time
from node import Node,validate
ROOT=pathlib.Path(__file__).resolve().parent
m=json.loads((ROOT/'sample.json').read_text());validate(m)
for r in m['routes']:os.environ[r['key_env']]=secrets.token_hex(20)
with tempfile.TemporaryDirectory(prefix='fredo-multi-') as td:
    root=pathlib.Path(td);nodes={n:Node(m,n,root/n) for n in m['nodes']}
    def tick():
        for n in nodes.values():n.tick()
    def route(r,side):return next(x for n in nodes.values() for x in n.routes if x.r['id']==r and x.side==side)
    def wait(predicate,seconds):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            tick()
            if predicate():return
            time.sleep(.2)
        raise AssertionError(json.dumps({n:[r.report() for r in v.routes] for n,v in nodes.items()},indent=2))
    def pos(r):
        try:return int(r.report()['out_time_us'] or 0)
        except ValueError:return 0
    try:
        wait(lambda:all(x.report()['state']=='flowing' and pos(x)>1500000 for n in nodes.values() for x in n.routes),40)
        initial={r['id']:pos(route(r['id'],'rx')) for r in m['routes']};gens={r['id']:route(r['id'],'rx').generation for r in m['routes']}
        main=route('match1-main','tx');(main.folder/'stop').touch()
        other=[r['id'] for r in m['routes'] if r['id']!='match1-main']
        wait(lambda:main.state=='disabled' and all(pos(route(r,'rx'))>initial[r]+2500000 and route(r,'rx').generation==gens[r] for r in other),20)
        isolation=True
        # Re-enable only MAIN, confirm a new independently supervised connection.
        (main.folder/'stop').unlink();wait(lambda:main.state=='flowing' and main.generation>=2 and route('match1-main','rx').generation>=2 and pos(route('match1-main','rx'))>1000000,40)
        after={r['id']:route(r['id'],'rx').report() for r in m['routes']}
        assert all(after[r]['generation']==gens[r] for r in other)
    finally:
        for n in nodes.values():n.close()
    rows=[]
    for r in m['routes']:
        rx=route(r['id'],'rx');caps=sorted(rx.folder.glob('capture-*.ts'),key=lambda p:p.stat().st_size,reverse=True);assert caps and caps[0].stat().st_size>0,r['id'];cap=caps[0]
        probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type,width,height,r_frame_rate','-of','json',str(cap)]));streams=probe['streams'];assert any(x['codec_type']=='audio' for x in streams)
        if r['kind']=='av':assert any(x['codec_type']=='video' and x['width']==1920 and x['height']==1080 and x['r_frame_rate']=='30000/1001' for x in streams),streams
        else:assert not any(x['codec_type']=='video' for x in streams)
        # Distinguish route identity with generated test tone, not just file existence.
        pcm=subprocess.check_output(['ffmpeg','-v','error','-i',str(cap),'-map','0:a:0','-t','0.5','-ac','1','-ar','8000','-f','s16le','-']);samples=array.array('h',pcm);assert len(samples)>2000
        hz=sum(a<=0<b for a,b in zip(samples,samples[1:]))*8000/len(samples);assert abs(hz-r['tone_hz'])<25,(r['id'],hz)
        subprocess.run(['ffmpeg','-v','error','-i',str(cap),'-t','1','-f','null','-'],check=True,timeout=20)
        rows.append({'id':r['id'],'kind':r['kind'],'rx_generation':after[r['id']]['generation'],'bytes':cap.stat().st_size,'tone_hz_measured':round(hz,1),'decoded':True})
    print(json.dumps({'scope':'three logical nodes on localhost, six encrypted real SRT routes, no WAN/SDI, no zero-frame-loss claim','main_disabled_others_continued':isolation,'main_reconnected':True,'other_receivers_never_restarted':True,'routes':rows,'passed':True},indent=2))
