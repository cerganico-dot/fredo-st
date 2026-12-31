from fractions import Fraction
import http.client, os, signal, base64, concurrent.futures, json, pathlib, re, subprocess, sys, tempfile, time, urllib.request, urllib.error, socket
ROOT=pathlib.Path(__file__).resolve().parent
port=18765
fmt=os.environ.get('FREDO_TEST_FORMAT','1080p2997')
expected={'1080p2997':Fraction(30000,1001),'1080p30':Fraction(30),'1080p50':Fraction(50),'1080p5994':Fraction(60000,1001),'1080p60':Fraction(60)}[fmt]
proc=subprocess.Popen([sys.executable,'-u',str(ROOT/'server.py'),'--port',str(port),'--srt-port','19123','--bitrate-mbps',os.environ.get('FREDO_TEST_BITRATE','4'),'--format',fmt,'--preset','ultrafast'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
try:
    for _ in range(3):
        line=proc.stdout.readline(); print(line.split(':')[0],flush=True)
        if 'Session password:' in line: token=line.split(':',1)[1].strip(); break
    else: raise AssertionError('no token')
    base=f'http://127.0.0.1:{port}'; auth='Basic '+base64.b64encode(('fredo:'+token).encode()).decode()
    def req(path, data=None):
        return urllib.request.urlopen(urllib.request.Request(base+path,data=data,headers={'Authorization':auth,'Content-Type':'application/json'}),timeout=25)
    try: urllib.request.urlopen(base+'/live',timeout=2); raise AssertionError('unauthorized stream')
    except urllib.error.HTTPError as e: assert e.code==401
    assert b'Fredo ST' in req('/').read()
    denied=http.client.HTTPConnection('127.0.0.1',port,source_address=('127.0.0.2',0),timeout=5)
    denied.request('GET','/api/status',headers={'Authorization':auth}); assert denied.getresponse().status==403; denied.close()
    def viewer(name):
        with req('/live') as stream:
            # Read complete boxes and exactly three fragments per client.
            import struct
            data=b''; fragments=0
            while fragments<3:
                h=stream.read(8); assert len(h)==8
                n,t=struct.unpack('>I4s',h); assert 8<=n<16*1024*1024
                box=stream.read(n-8); assert len(box)==n-8; data+=h+box
                fragments+=t==b'mdat'
        with tempfile.TemporaryDirectory() as tmp:
            path=pathlib.Path(tmp)/'clip.mp4'; path.write_bytes(data)
            probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_name,codec_type,width,height,r_frame_rate','-of','json',str(path)])); assert {s['codec_type'] for s in probe['streams']}=={'audio','video'}
            video=next(s for s in probe['streams'] if s['codec_type']=='video'); assert (video['width'],video['height'])==(1920,1080) and Fraction(video['r_frame_rate'])==expected, video
            subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(path),'-f','null','-'],check=True,timeout=20)
        req('/api/metrics',json.dumps(dict(id=name,played_s=1,buffer_ahead_s=.5,total_frames=30,dropped_frames=0,reconnects=0)).encode()).read()
        return {'id':name,'fragments':fragments,'audio_video_decoded':True,'resolution':'1920x1080','fps':str(expected)}
    with concurrent.futures.ThreadPoolExecutor(2) as ex: rows=list(ex.map(viewer,['pc','tablet']))
    time.sleep(4)
    status=json.loads(req('/api/status').read()); assert len(status['receivers'])==2; assert status['target_video_mbps']==int(os.environ.get('FREDO_TEST_BITRATE','4')); assert status['generated_payload_mbps'] and .7*status['target_video_mbps'] <= status['generated_payload_mbps'] <= 1.4*status['target_video_mbps'], status
    print(json.dumps({'scope':'two simulated HTTP clients; actual local SRT pipeline; no physical tablet or 5G','unauthorized_rejected':True,'non_allowlisted_source_rejected':True,'clients':rows,'metrics_receivers':len(status['receivers']),'target_video_mbps':status['target_video_mbps'],'generated_payload_mbps':status['generated_payload_mbps'],'passed':True},indent=2))
finally:
    proc.send_signal(signal.SIGINT)
    try: proc.wait(timeout=5)
    except subprocess.TimeoutExpired: proc.kill();proc.wait()
    print(re.sub(r'passphrase=[a-fA-F0-9]+','passphrase=REDACTED',proc.stderr.read()),file=sys.stderr)
