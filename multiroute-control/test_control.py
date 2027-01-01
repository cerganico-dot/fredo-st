import base64,concurrent.futures,json,os,pathlib,re,secrets,subprocess,tempfile,threading,time,urllib.request,urllib.error
from node import Node
from control import Control,NodeBridge,server
base=pathlib.Path(__file__).resolve().parent;m=json.loads((base/'sample.json').read_text())
for r in m['routes']:os.environ[r['key_env']]=secrets.token_hex(20)
with tempfile.TemporaryDirectory() as tmp:
    root=pathlib.Path(tmp);password=secrets.token_hex(20);tokens={n:secrets.token_hex(20) for n in m['nodes']};control=Control(m,root/'desired.json',password,tokens);web=server(control,port=0);thread=threading.Thread(target=web.serve_forever,daemon=True);thread.start();url=f'http://127.0.0.1:{web.server_port}'
    nodes={n:Node(m,n,root/n) for n in m['nodes']};bridges={n:NodeBridge(url,n,tokens[n]) for n in nodes};auth='Basic '+base64.b64encode(('operator:'+password).encode()).decode();last=0
    def req(path,body=None,csrf=None,authorization=auth):
        h={'Authorization':authorization,'Content-Type':'application/json'}
        if csrf:h['X-Fredo-Control']=csrf
        return urllib.request.urlopen(urllib.request.Request(url+path,data=None if body is None else json.dumps(body).encode(),headers=h),timeout=4)
    def tick():
        global last
        for n,node in nodes.items():
            desired=bridges[n].take()
            if desired is not None:node.apply(desired)
            status=node.tick()
            if time.monotonic()-last>.5:bridges[n].submit(status)
        if time.monotonic()-last>.5:last=time.monotonic()
    def wait(check,timeout=45):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            tick();s=control.state()
            if check(s):return s
            time.sleep(.2)
        raise AssertionError(json.dumps(control.state(),indent=2))
    def row(s,rid):return next(r for r in s['routes'] if r['id']==rid)
    def pos(r):return int(r['rx'].get('out_time_us') or 0)
    try:
        # Authentication split: node credentials cannot access operator panel; wrong node key rejected.
        for path,body,credential,code in [('/',None,'Bearer '+tokens['EDGE'],401),('/api/node/CORE_A',{'node':'CORE_A','routes':[]},'Bearer '+tokens['EDGE'],403),('/api/route',{'id':'match1-main','desired':{'enabled':False,'format':'1080p2997','bitrate_mbps':4}},auth,403)]:
            try:req(path,body,authorization=credential);raise AssertionError('unauthorized call succeeded')
            except urllib.error.HTTPError as e:assert e.code==code
        page=req('/').read().decode();csrf=re.search("const csrf='([^']+)'",page)[1];assert 'Fredo ST / Control' in page
        s=wait(lambda x:all(r['tx']['state']=='flowing' and r['rx']['state']=='flowing' and pos(r)>1000000 for r in x['routes']));others={r['id']:(r['rx']['generation'],pos(r)) for r in s['routes'] if r['id']!='match1-main'}
        cfg={'enabled':False,'format':'1080p2997','bitrate_mbps':4};assert req('/api/route',{'id':'match1-main','desired':cfg},csrf).status==202
        s=wait(lambda x:row(x,'match1-main')['tx']['state']=='disabled' and all(row(x,r)['rx'].get('generation')==g and pos(row(x,r))>p+1500000 for r,(g,p) in others.items()))
        cfg={'enabled':True,'format':'1080p2997','bitrate_mbps':8};assert req('/api/route',{'id':'match1-main','desired':cfg},csrf).status==202
        s=wait(lambda x:row(x,'match1-main')['tx']['state']=='flowing' and row(x,'match1-main')['rx']['state']=='flowing' and row(x,'match1-main')['tx'].get('target_mbps')==8 and row(x,'match1-main')['tx'].get('generation',0)>=2 and pos(row(x,'match1-main'))>1000000)
        assert all(row(s,r)['rx'].get('generation')==g for r,(g,p) in others.items());assert Control(m,root/'desired.json',password,tokens).desired['match1-main']==cfg
        # Simulate central server loss; all data-plane routes remain active.
        before={r['id']:pos(r) for r in s['routes']};web.shutdown();web.server_close();deadline=time.monotonic()+3.5
        while time.monotonic()<deadline:tick();time.sleep(.2)
        for n in nodes.values():
            for route in n.routes:
                if route.side=='rx':assert int(route.report()['out_time_us'] or 0)>before[route.r['id']]
        print(json.dumps({'scope':'three logical nodes, real SRT media, private control loopback','routes':6,'operator_auth_and_node_isolation':True,'main_remote_disabled_then_reenabled_at_8_mbps':True,'other_five_rx_generations_unchanged':True,'control_outage_media_continued':True,'desired_state_persisted':True,'passed':True},indent=2))
    finally:
        for n in nodes.values():n.close()
        if thread.is_alive():web.shutdown();web.server_close()
