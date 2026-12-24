"""Bounded loopback transport checks. No real streams, accounts or credentials."""
import argparse
import concurrent.futures
import json
import pathlib
import re
import secrets
import subprocess as sp
import tempfile
import time


def stop(p):
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=3)
        except sp.TimeoutExpired:
            p.kill()
            p.wait()
    return p.returncode


def ready(p, port):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and p.poll() is None:
        sockets = sp.run(['ss', '-Huanp'], capture_output=True, text=True, check=True).stdout
        if any(re.search(rf':{port}\s', line) and f'pid={p.pid},' in line for line in sockets.splitlines()):
            return True
        time.sleep(.1)
    return False


def case(root, proto, mode, port):
    key = secrets.token_hex(20)
    bad = secrets.token_hex(20)
    d = root / f'{proto}-{mode}'
    d.mkdir()
    out = d / 'received.ts'
    def url(rx):
        secret = key if rx or mode == 'correct' else bad if mode == 'wrong' else ''
        if proto == 'srt':
            return f'srt://127.0.0.1:{port}?mode={"listener" if rx else "caller"}&latency=200000&enforced_encryption=1' + (f'&pbkeylen=32&passphrase={secret}' if secret else '')
        return f'rist://{"@" if rx else ""}127.0.0.1:{port}'
    def rist_opts(rx):
        secret = key if rx or mode=='correct' else bad if mode=='wrong' else ''
        return ['-secret',secret,'-encryption','256','-rist_profile','main','-log_level','7'] if proto=='rist' and secret else []
    ff = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'info']
    with (d/'rx.log').open('w') as rxlog, (d/'tx.log').open('w') as txlog:
        rx = sp.Popen(ff + ['-y'] + rist_opts(True) + ['-i',url(True),'-map','0:v:0','-t','3','-c','copy',str(out)], stderr=rxlog, stdout=sp.DEVNULL)
        tx = None
        try:
            listening = ready(rx,port)
            if listening:
                tx = sp.Popen(ff + ['-re','-f','lavfi','-i','testsrc2=size=320x180:rate=25','-t','6','-an','-c:v','libx264','-threads','1','-preset','ultrafast','-g','25','-f','mpegts'] + rist_opts(False) + [url(False)], stderr=txlog, stdout=sp.DEVNULL)
                try:
                    tx.wait(timeout=9)
                except sp.TimeoutExpired:
                    pass
                if mode=='correct':
                    try:
                        rx.wait(timeout=3)
                    except sp.TimeoutExpired:
                        pass
                else:
                    time.sleep(.5)
        finally:
            txrc = stop(tx) if tx else None
            rxrc = stop(rx)
    nbytes = out.stat().st_size if out.exists() else 0
    frames = 0
    decoded = False
    if nbytes:
        probe = sp.run(['ffprobe','-v','error','-select_streams','v:0','-count_frames','-show_entries','stream=nb_read_frames','-of','json',str(out)], capture_output=True, text=True)
        if probe.returncode == 0:
            streams = json.loads(probe.stdout).get('streams',[])
            if streams and streams[0].get('nb_read_frames','').isdigit():
                frames=int(streams[0]['nb_read_frames'])
        decoded = sp.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',str(out),'-map','0:v:0','-f','null','-'], capture_output=True).returncode==0
    rx_logs = (d/'rx.log').read_text(errors='replace')
    logs = rx_logs + '\n' + (d/'tx.log').read_text(errors='replace')
    rejection = []
    if proto=='srt' and mode=='wrong' and re.search(r'BADSECRET|incorrect passphrase',rx_logs,re.I):
        rejection = ['Receiver reports wrong secret']
    elif proto=='srt' and mode=='none' and re.search(r'UNSECURE|password required|peer does not.*rejecting connection per enforced encryption',rx_logs,re.I):
        rejection = ['Receiver reports missing encryption']
    elif proto=='rist' and mode=='wrong':
        # Wrong-key traffic is undecodable, not an SRT-style explicit password rejection.
        if 'Malformed packet, rtp flag value' in rx_logs and ('Disabling packet processing till new NONCE' in rx_logs or 'handshake is still pending' in rx_logs):
            rejection = ['Receiver saw malformed RTP and disabled/ignored processing']
    elif proto=='rist' and mode=='none' and 'We expect encrypted data and the peer sent clear communication, ignoring' in rx_logs:
        rejection = ['Receiver explicitly ignored clear communication']
    # Never export process arguments, generated keys, video, or raw logs.
    attempted = tx is not None
    invalid_option = bool(re.search(r'Unknown or invalid parameter|Unrecognized option|Option .* not found|Error parsing', logs, re.I))
    passed = listening and attempted and not invalid_option and (decoded and frames>=50 and rxrc==0 if mode=='correct' else nbytes==0 and bool(rejection))
    return dict(protocol=proto,mode=mode,receiver_bound=listening,sender_started=attempted,receiver_rc=rxrc,sender_rc=txrc,bytes=nbytes,frames=frames,decoded=decoded,rejection_evidence=bool(rejection) and mode!='correct',passed=passed,invalid_option=invalid_option,diagnostics=rejection)


def protocol(root, proto, port):
    # Positive controls on the same port bracket the two unauthorized attempts.
    rows = [case(root,proto,'correct',port),case(root,proto,'wrong',port),case(root,proto,'none',port)]
    # Use a fresh directory but the same bind address and port.
    after = root/'after'
    after.mkdir(exist_ok=True)
    control = case(after,proto,'correct',port)
    control['mode']='correct_after'
    rows.append(control)
    return rows


def main():
    p=argparse.ArgumentParser(); p.add_argument('--output',default='summary.json'); args=p.parse_args()
    version=sp.run(['ffmpeg','-version'],capture_output=True,text=True,check=True).stdout.splitlines()[0]
    with tempfile.TemporaryDirectory(prefix='fredo-loopback-') as tmp:
        root=pathlib.Path(tmp)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            sr=pool.submit(protocol,root,'srt',19200); ri=pool.submit(protocol,root,'rist',19204)
            rows=sr.result()+ri.result()
    result={'scope':'loopback only; not proof of remote access control or confidentiality','ffmpeg':version,'checks':rows,'passed':all(row['passed'] for row in rows)}
    pathlib.Path(args.output).write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))
    return 0 if result['passed'] else 1


if __name__=='__main__':
    raise SystemExit(main())
