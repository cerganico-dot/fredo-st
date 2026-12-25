"use strict";
const $=id=>document.getElementById(id);
let bearer="", me=null, pc=null, sid=null, track=null, ctx=null, oscillator=null, busy=false, pollBusy=false, polling=null, transmitting=false;
const status=t=>{$("status").textContent=t;};
async function api(path,body){
  const headers={"Authorization":"Bearer "+bearer};
  const options={headers,cache:"no-store"};
  if(body){headers["Content-Type"]="application/json";options.method="POST";options.body=JSON.stringify(body);}
  const result=await fetch(path,options);
  if(!result.ok)throw Error("Señalización rechazada ("+result.status+")");
  return result.json();
}
async function createTone(){
  if(track)return;
  ctx=new AudioContext();
  await ctx.resume();
  oscillator=ctx.createOscillator();
  oscillator.frequency.value=700;
  const gain=ctx.createGain();gain.gain.value=0.025;
  const out=ctx.createMediaStreamDestination();
  oscillator.connect(gain);gain.connect(out);
  oscillator.start();
  track=out.stream.getAudioTracks()[0];
  track.enabled=false;
}
function setTransmit(on){
  transmitting=on;
  if(track)track.enabled=on;
  $("ptt").textContent=on?"Silenciar prueba":"Emitir tono de prueba";
}
function disconnect(){
  if(pc)pc.close();
  pc=null;sid=null;busy=false;
  setTransmit(false);
  $("call").disabled=!me||me.role!=="director";
  $("ptt").disabled=true;$("leave").disabled=true;
  $("remote").srcObject=null;
  status("Desconectado");
}
function updateState(local){
  if(local!==pc)return;
  status("WebRTC: "+local.connectionState);
  $("call").disabled=true;
  $("ptt").disabled=local.connectionState!=="connected"||!track||!local.getSenders().some(s=>s.track===track);
  $("leave").disabled=false;
}
function createPeer(){
  const local=new RTCPeerConnection({iceServers:[]});
  pc=local;
  local.onconnectionstatechange=()=>updateState(local);
  local.ontrack=e=>{$("remote").srcObject=new MediaStream([e.track]);};
  return local;
}
async function completeICE(local){
  if(local.iceGatheringState==="complete")return;
  await new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{local.removeEventListener("icegatheringstatechange",check);reject(Error("ICE timeout"));},9000);
    function check(){if(local.iceGatheringState==="complete"){clearTimeout(timer);local.removeEventListener("icegatheringstatechange",check);resolve();}}
    local.addEventListener("icegatheringstatechange",check);check();
  });
}
async function offer(){
  if(!me||me.role!=="director"||pc||busy)return;
  const target=me.peers.find(p=>p.id===$("peer").value);
  if(!target)throw Error("Seleccione destino válido");
  busy=true;$("call").disabled=true;
  try{
    const local=createPeer();
    await createTone();
    local.addTransceiver(track,{direction:target.role==="talent"?"sendonly":"sendrecv"});
    await local.setLocalDescription(await local.createOffer());
    await completeICE(local);
    const receipt=await api("/signal",{type:"offer",target:target.id,sdp:local.localDescription.sdp});
    sid=receipt.session;
    status("Esperando respuesta");
  }catch(e){disconnect();status(e.message);}
  finally{busy=false;}
}
async function receive(message){
  if(message.type==="offer"){
    if(!me||me.role==="director"||pc||busy)return;
    busy=true;
    try{
      const local=createPeer();
      sid=message.session;
      await local.setRemoteDescription({type:"offer",sdp:message.sdp});
      const transceiver=local.getTransceivers()[0];
      if(me.role==="camera"){
        await createTone();
        await transceiver.sender.replaceTrack(track);
        transceiver.direction="sendrecv";
      }else{
        transceiver.direction="recvonly";
      }
      await local.setLocalDescription(await local.createAnswer());
      await completeICE(local);
      await api("/signal",{type:"answer",session:sid,sdp:local.localDescription.sdp});
      updateState(local);
    }catch(e){disconnect();status(e.message);}
    finally{busy=false;}
  }else if(message.type==="answer"&&pc&&message.session===sid){
    try{await pc.setRemoteDescription({type:"answer",sdp:message.sdp});updateState(pc);}
    catch(e){disconnect();status(e.message);}
  }
}
async function poll(){
  if(!me||busy||pollBusy)return;
  pollBusy=true;
  try{const messages=await api("/inbox");for(const message of messages)await receive(message);}
  catch(e){status(e.message);}
  finally{pollBusy=false;}
}
$("login").onclick=async()=>{
  if(me)return;
  $("login").disabled=true;
  bearer=$("token").value;
  try{
    me=await api("/me");
    $("token").value="";$("token").disabled=true;
    $("identity").textContent=me.id+" · "+me.role;
    if(me.role!=="talent")await createTone();
    for(const p of me.peers){const option=document.createElement("option");option.value=p.id;option.textContent=p.id+" · "+p.role;$("peer").append(option);}
    $("peer").disabled=me.role!=="director";
    $("call").disabled=me.role!=="director";
    status("Autorizado, listo");
    polling=setInterval(poll,220);
  }catch(e){bearer="";me=null;$("login").disabled=false;status(e.message);}
};
$("call").onclick=()=>offer();
$("ptt").onclick=()=>{if(!$("ptt").disabled)setTransmit(!transmitting);};
$("leave").onclick=disconnect;
window.addEventListener("pagehide",()=>{clearInterval(polling);disconnect();if(track)track.stop();if(ctx)ctx.close();});
// Sanitized metrics for reproducible browser lab, no SDP, addresses, or tokens.
window.labSnapshot=async()=>{
  if(!pc)return null;
  const stats=await pc.getStats();
  let received=0,sent=0,dtls=null,codec=null;
  for(const s of stats.values()){
    if(s.type==="inbound-rtp"&&s.kind==="audio")received+=s.packetsReceived||0;
    if(s.type==="outbound-rtp"&&s.kind==="audio")sent+=s.packetsSent||0;
    if(s.type==="transport"&&s.dtlsState)dtls=s.dtlsState;
    if(s.type==="codec"&&s.mimeType&&s.mimeType.toLowerCase()==="audio/opus")codec="Opus";
  }
  return {connection:pc.connectionState,dtls,codec,received,sent,directions:pc.getTransceivers().map(t=>t.currentDirection),transmitting,hasLocalTrack:!!track};
};
