"""Two OS processes with network sockets on localhost; field bootstrap integration."""
import io,json,pathlib,re,subprocess,sys,tempfile,time,urllib.request,zipfile,shutil
ROOT=pathlib.Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as tmp:
    root=pathlib.Path(tmp);pc=root/'pc';pc.mkdir();edge=root/'edge';edge.mkdir()
    for name in ('node.py','control.py','panel.html','sample.json','field.py'):shutil.copy(ROOT/name,pc/name)
    with (root/'pc.log').open('w') as log:
        p=subprocess.Popen([sys.executable,str(pc/'field.py'),'pc','--pc-ip','127.0.0.1','--android-ip','127.0.0.1','--port','28765','--seconds','60','--profile','720p30'],stdout=log,stderr=log)
        e=None
        try:
            end=time.monotonic()+15
            while time.monotonic()<end:
                match=re.search(r'http://127\.0\.0\.1:28765/pair/[\w-]+',(root/'pc.log').read_text())
                if match:break
                if p.poll() is not None:raise AssertionError('PC failed to start')
                time.sleep(.25)
            else:raise AssertionError('No pairing URL')
            with urllib.request.urlopen(match[0],timeout=5) as resp:bundle=resp.read()
            with zipfile.ZipFile(io.BytesIO(bundle)) as z:z.extractall(edge)
            with (root/'edge.log').open('w') as elog:
                e=subprocess.Popen([sys.executable,str(edge/'field.py'),'android'],stdout=elog,stderr=elog)
                deadline=time.monotonic()+45
                while time.monotonic()<deadline:
                    files=list(pc.glob('field-*/field-report.json'))
                    if files:
                        report=json.loads(files[0].read_text())
                        if report['longest_observed_all_six_flow_s']>=4:
                            assert report['maximum_simultaneous_routes']==6
                            assert report['state']['nodes']['EDGE']['peer']=='127.0.0.1'
                            print(json.dumps({'scope':'two independent OS processes on loopback, not physical sites','pairing':True,'routes':6,'simultaneous_s':report['longest_observed_all_six_flow_s'],'passed':True}));break
                    if p.poll() is not None or e.poll() is not None:raise AssertionError('node exited')
                    time.sleep(.5)
                else:raise AssertionError('six routes not observed together')
        finally:
            for child in (e,p):
                if child is not None and child.poll() is None:
                    import signal
                    child.send_signal(signal.SIGINT)
                    try:child.wait(8)
                    except subprocess.TimeoutExpired:child.kill();child.wait()
