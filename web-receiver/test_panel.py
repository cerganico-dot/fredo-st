import base64, http.client, json, pathlib, re, signal, subprocess, sys, time, urllib.request, urllib.error
from server import Pipeline, start
root=pathlib.Path(__file__).resolve().parent
# An allowlisted simulated remote endpoint may watch, not operate.
control=Pipeline(None, 19999,4); web=start(0,'temporary-test',control, '127.0.0.1',('127.0.0.2',))
import threading
threading.Thread(target=web.serve_forever,daemon=True).start()
auth='Basic '+base64.b64encode(b'fredo:temporary-test').decode(); remote=http.client.HTTPConnection('127.0.0.1',web.server_port,source_address=('127.0.0.2',0),timeout=5)
remote.request('GET','/',headers={'Authorization':auth}); response=remote.getresponse(); assert response.status==200; response.read(); remote.close()
remote=http.client.HTTPConnection('127.0.0.1',web.server_port,source_address=('127.0.0.2',0),timeout=5)
remote.request('GET','/operator',headers={'Authorization':auth}); assert remote.getresponse().status==403; remote.close()
remote=http.client.HTTPConnection('127.0.0.1',web.server_port,source_address=('127.0.0.2',0),timeout=5)
remote.request('POST','/api/control',body=json.dumps(dict(bitrate_mbps=8,resolution='1080p60',preset='ultrafast')),headers={'Authorization':auth,'X-Fredo-Control':control.csrf,'Content-Type':'application/json'}); assert remote.getresponse().status==403;remote.close();web.shutdown();web.server_close();control.close()
proc=subprocess.Popen([sys.executable,'-u',str(root/'server.py'),'--port','18767','--srt-port','19125'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
try:
    for _ in range(3):
        line=proc.stdout.readline()
        if 'Session password:' in line: token=line.split(':',1)[1].strip();break
    else: raise RuntimeError('server unavailable')
    auth='Basic '+base64.b64encode(('fredo:'+token).encode()).decode(); base='http://127.0.0.1:18767'
    def request(path,data=None,csrf=None):
        headers={'Authorization':auth,'Content-Type':'application/json'}
        if csrf: headers['X-Fredo-Control']=csrf
        return urllib.request.urlopen(urllib.request.Request(base+path,data=None if data is None else json.dumps(data).encode(),headers=headers),timeout=20)
    def status(): return json.loads(request('/api/status').read())
    def ready(g):
        for _ in range(100):
            s=status()
            if s['generation']==g and s['phase']=='live' and s['generated_payload_mbps'] is not None:return s
            if s['phase']=='error':raise AssertionError(s)
            time.sleep(.2)
        raise AssertionError('source did not restart')
    initial=ready(1); assert initial['target_video_mbps']==4
    page=request('/operator').read().decode(); csrf=re.search(r"const csrf='([^']+)'",page)[1]
    cfg={'bitrate_mbps':8,'resolution':'1080p60','preset':'ultrafast'}
    for body,key,code in [(cfg,None,403),({**cfg,'bitrate_mbps':23},csrf,400)]:
        try: request('/api/control',body,key);raise AssertionError('invalid change accepted')
        except urllib.error.HTTPError as e: assert e.code==code
    assert request('/api/control',cfg,csrf).status==202
    changed=ready(2); assert changed['configuration']==cfg and 5.6<=changed['generated_payload_mbps']<=11.2
    import struct,tempfile
    with request('/live') as r:
        data=b'';count=0
        while count<3:
            h=r.read(8);assert len(h)==8;n,t=struct.unpack('>I4s',h);assert 8<=n<16*1024*1024;data+=h+r.read(n-8);count+=t==b'mdat'
    with tempfile.TemporaryDirectory() as d:
        clip=pathlib.Path(d)/'new.mp4';clip.write_bytes(data)
        meta=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type,width,height,r_frame_rate','-of','json',str(clip)]));v=next(s for s in meta['streams'] if s['codec_type']=='video');assert (v['width'],v['height'])==(1920,1080) and v['r_frame_rate']=='60/1',v;assert any(s['codec_type']=='audio' for s in meta['streams']);subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(clip),'-f','null','-'],check=True,timeout=20)
    print(json.dumps({'remote_viewer_allowed_control_denied':True,'csrf_rejected':True,'invalid_bitrate_rejected':True,'generation_before':initial['generation'],'generation_after':changed['generation'],'config_after':changed['configuration'],'estimated_mbps':changed['generated_payload_mbps'],'new_audio_video_decoded':True,'passed':True},indent=2))
finally:
    proc.send_signal(signal.SIGINT)
    try:proc.wait(timeout=10)
    except subprocess.TimeoutExpired:proc.kill();proc.wait()
