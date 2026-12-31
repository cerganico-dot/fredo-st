import os, pathlib, subprocess, sys, signal, time, json
from playwright.sync_api import sync_playwright
root=pathlib.Path(__file__).resolve().parent
p=subprocess.Popen([sys.executable,'-u',str(root/'server.py'),'--port','18766','--srt-port','19124','--bitrate-mbps',os.environ.get('FREDO_TEST_BITRATE','4'),'--format',os.environ.get('FREDO_TEST_FORMAT','1080p2997'),'--preset','ultrafast'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
try:
    for i in range(3):
        line=p.stdout.readline()
        if 'Session password:' in line: token=line.split(':',1)[1].strip();break
    else: raise RuntimeError('server did not start')
    with sync_playwright() as w:
        b=w.chromium.launch(executable_path=os.environ.get('CHROME_BIN','/usr/bin/google-chrome'),headless=True,args=['--no-sandbox','--autoplay-policy=no-user-gesture-required'])
        contexts=[b.new_context(http_credentials={'username':'fredo','password':token}) for _ in range(2)]
        pages=[c.new_page() for c in contexts]
        for page in pages:
            page.goto('http://127.0.0.1:18766/');page.get_by_role('button',name='Conectar').click()
        rows=[]
        for page in pages:
            try: page.wait_for_function('document.querySelector("video").getVideoPlaybackQuality().totalVideoFrames>30',timeout=25000)
            except Exception:
                print(page.evaluate('''() => ({status:document.querySelector('#status').textContent, error:document.querySelector('video').error?.message, ready:document.querySelector('video').readyState, paused:document.querySelector('video').paused, time:document.querySelector('video').currentTime, ranges:Array.from({length:document.querySelector('video').buffered.length},(_,i)=>[document.querySelector('video').buffered.start(i),document.querySelector('video').buffered.end(i)]), mse:MediaSource.isTypeSupported('video/mp4; codecs="avc1.4d402a, mp4a.40.2"')})'''),flush=True); raise
            rows.append(page.evaluate('''() => ({frames:document.querySelector('video').getVideoPlaybackQuality().totalVideoFrames,dropped:document.querySelector('video').getVideoPlaybackQuality().droppedVideoFrames, current:document.querySelector('video').currentTime})'''))
        pages[0].wait_for_function("document.querySelector('#receivers').textContent==='2'",timeout=8000)
        operator=contexts[0].new_page();operator.goto('http://127.0.0.1:18766/operator');operator.wait_for_function('document.querySelector("#phase").textContent==="En vivo"')
        operator.locator('#bitrate').fill('8');operator.locator('#resolution').select_option('1080p60');operator.locator('#preset').select_option('ultrafast');operator.get_by_role('button',name='Aplicar compresión').click()
        operator.wait_for_function('document.querySelector("#target").textContent==="8 Mbps" && document.querySelector("#phase").textContent==="En vivo"',timeout=30000)
        for page in pages: page.wait_for_function('reconnects>0 && document.querySelector("video").videoWidth===1920 && document.querySelector("video").getVideoPlaybackQuality().totalVideoFrames>30',timeout=35000)
        print(json.dumps({'scope':'two Chromium browser sessions, LAN loopback only','clients':rows,'operator_reconfiguration':True,'both_reconnected_at_1080p':True,'passed':True},indent=2));b.close()
finally:
    p.send_signal(signal.SIGINT)
    try:p.wait(timeout=7)
    except subprocess.TimeoutExpired:p.kill();p.wait()
