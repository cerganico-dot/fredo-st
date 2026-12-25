"""Run actual endpoint and Chromium WebRTC acceptance tests; synthetic audio only."""
import json, secrets, threading, time, urllib.error, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright
from server import create_server, validate_sdp

def devices():
    return {identifier:{"role":role,"token":secrets.token_urlsafe(32)} for identifier,role in [
        ("director-01","director"),("camera-01","camera"),("talent-01","talent")]}

def start(config):
    srv=create_server(config)
    thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
    return srv,f"http://127.0.0.1:{srv.server_port}"

def req(base,path,token=None,body=None):
    headers={}
    if token: headers["Authorization"]="Bearer "+token
    if body is not None: headers["Content-Type"]="application/json"
    request=urllib.request.Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
    try:
        with urllib.request.urlopen(request,timeout=5) as response:
            return response.status,json.load(response)
    except urllib.error.HTTPError as ex:
        return ex.code,json.load(ex)

def sdp(direction):
    return "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=fingerprint:sha-256 "+":".join(["00"]*32)+"\r\na="+direction+"\r\n"

results=[]
def record(label,actual,expected):
    if actual!=expected:
        raise AssertionError(f"{label}: expected {expected!r}, observed {actual!r}")
    results.append({"check":label,"status":"PASS"})

def policy():
    config=devices()
    srv,base=start(config)
    d=config["director-01"]["token"];c=config["camera-01"]["token"];t=config["talent-01"]["token"]
    try:
        record("missing token rejected",req(base,"/me")[0],401)
        record("wrong token rejected",req(base,"/inbox",secrets.token_urlsafe(32))[0],401)
        record("distinct device identity",req(base,"/me",c)[1]["id"],"camera-01")
        record("cross-role peer lists",req(base,"/me",t)[1]["peers"],[{"id":"director-01","role":"director"}])
        record("camera cannot initiate",req(base,"/signal",c,{"type":"offer","target":"talent-01","sdp":sdp("sendrecv")})[0],403)
        record("sender spoof field rejected",req(base,"/signal",d,{"type":"offer","target":"camera-01","sdp":sdp("sendrecv"),"from":"talent-01"})[0],400)
        record("IFB cannot be bidirectional",req(base,"/signal",d,{"type":"offer","target":"talent-01","sdp":sdp("sendrecv")})[0],400)
        record("plain RTP rejected",req(base,"/signal",d,{"type":"offer","target":"camera-01","sdp":sdp("sendrecv").replace("UDP/TLS/RTP/SAVPF","RTP/AVP")})[0],400)
        record("video/media injection rejected",req(base,"/signal",d,{"type":"offer","target":"camera-01","sdp":sdp("sendrecv")+"m=video 9 UDP/TLS/RTP/SAVPF 96\r\n"})[0],400)
        code,msg=req(base,"/signal",d,{"type":"offer","target":"talent-01","sdp":sdp("sendonly")})
        record("valid director IFB offer",code,200)
        session=msg["session"]
        record("unrelated camera sees no offer",req(base,"/inbox",c)[1],[])
        inbox=req(base,"/inbox",t)[1]
        record("IFB offer delivered only to talent",[(i["from"],i["session"]) for i in inbox],[("director-01",session)])
        record("unrelated device cannot answer",req(base,"/signal",c,{"type":"answer","session":session,"sdp":sdp("recvonly")})[0],403)
        record("talent cannot send media",req(base,"/signal",t,{"type":"answer","session":session,"sdp":sdp("sendrecv")})[0],400)
        record("talent receive-only answer",req(base,"/signal",t,{"type":"answer","session":session,"sdp":sdp("recvonly")})[0],200)
        record("replayed answer rejected",req(base,"/signal",t,{"type":"answer","session":session,"sdp":sdp("recvonly")})[0],403)
        record("answer delivered to director",[(i["from"],i["session"]) for i in req(base,"/inbox",d)[1]],[("talent-01",session)])
    finally:
        srv.shutdown();srv.server_close()

def login(page,base,identifier,config):
    page.goto(base)
    page.locator("#token").fill(config[identifier]["token"])
    page.locator("#login").click()
    page.wait_for_function("document.querySelector('#status').textContent==='Autorizado, listo'",timeout=10000)

def wait_metrics(page,condition,timeout):
    # Use explicitly awaited snapshots instead of evaluating an async predicate in wait_for_function.
    deadline=time.monotonic()+timeout
    latest=None
    while time.monotonic()<deadline:
        latest=page.evaluate("labSnapshot()")
        if latest and condition(latest):
            return latest
        page.wait_for_timeout(150)
    status=page.locator("#status").inner_text()
    raise AssertionError(f"WebRTC metrics timeout: status={status!r}, snapshot={latest!r}")

def await_connection(page):
    return wait_metrics(page,lambda s:s["connection"]=="connected" and s["dtls"]=="connected",30)

def metrics(page,min_in,min_out):
    return wait_metrics(page,lambda s:s["received"]>=min_in and s["sent"]>=min_out,20)

def browser_pair(browser,peer,ifb):
    config=devices()
    srv,base=start(config)
    director=browser.new_page()
    remote=browser.new_page()
    try:
        login(director,base,"director-01",config)
        login(remote,base,peer,config)
        director.locator("#peer").select_option(peer)
        director.locator("#call").click()
        await_connection(director);await_connection(remote)
        director.locator("#ptt").click()
        if not ifb: remote.locator("#ptt").click()
        initial=metrics(director,0 if ifb else 15,15)
        other=metrics(remote,15,0 if ifb else 15)
        prefix="IFB" if ifb else "Intercom"
        record(prefix+" DTLS connected",initial["dtls"],"connected")
        record(prefix+" director RTP direction",initial["directions"],["sendonly" if ifb else "sendrecv"])
        record(prefix+" remote RTP direction",other["directions"],["recvonly" if ifb else "sendrecv"])
        record(prefix+" remote received packets",other["received"]>=15,True)
        if ifb:
            record("IFB talent has no synthetic/local source",other["hasLocalTrack"],False)
            record("IFB talent cannot PTT",remote.locator("#ptt").is_disabled(),True)
            record("IFB director received no RTP audio",initial["received"],0)
            record("IFB talent sent no RTP audio",other["sent"],0)
        else:
            record("Intercom director received packets",initial["received"]>=15,True)
            record("Intercom camera can transmit",other["transmitting"],True)
        director.locator("#ptt").click()
        record(prefix+" director PTT off",director.evaluate("labSnapshot()")["transmitting"],False)
        if not ifb:
            remote.locator("#ptt").click()
            record("Intercom camera PTT off",remote.evaluate("labSnapshot()")["transmitting"],False)
        director.locator("#leave").click()
        record(prefix+" disconnect works",director.locator("#status").inner_text(),"Desconectado")
        return {"director":initial,"remote":other}
    finally:
        director.close();remote.close();srv.shutdown();srv.server_close()

def main():
    policy()
    with sync_playwright() as p:
        browser=p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        intercom=browser_pair(browser,"camera-01",False)
        ifb=browser_pair(browser,"talent-01",True)
        version=browser.version
        browser.close()
    report={"scope":"loopback, one computer, synthetic tone only; no WAN security certification",
            "chromium":version,"checks":results,"passed":len(results),"intercom":intercom,"ifb":ifb}
    output=Path("intercom-results.json");output.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))
if __name__=="__main__":
    main()
