"""Admin panel for linked-device pilot."""
from fastapi import APIRouter, Depends
from fastapi.responses import Response
from .super_admin import require_super_admin
from .whatsapp_web_pilot import router as pilot_router, _configured
router = APIRouter()
router.include_router(pilot_router)
@router.get("/api/whatsapp-web/status")
def status(_=Depends(require_super_admin)):
    return {"mode":"pilot" if _configured() else "manual", "connection":"not_verified", "automated_transport":False, "android_bridge":"unchanged"}
@router.get("/whatsapp-web-dashboard.js")
def script():
    return Response(JS, media_type="application/javascript", headers={"Cache-Control":"no-store"})
JS = r"""
(()=>{
 let button=null,panel=null,timer=null,identity='',busy=false;
 const el=(tag,text)=>{const n=document.createElement(tag);if(text)n.textContent=text;return n};
 async function api(path,method='GET',body){
  const token=localStorage.getItem('phygital_token')||'';
  const r=await fetch('/api/whatsapp-web/'+path,{method,cache:'no-store',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});
  if(token!==localStorage.getItem('phygital_token'))throw Error('Sesión cambiada');
  if(!r.ok)throw Error('HTTP '+r.status);
  return r.json();
 }
 function close(){clearInterval(timer);timer=null;panel?.remove();panel=null}
 function clear(){close();button?.remove();button=null}
 async function open(){
  if(panel){close();return}
  panel=el('section');panel.style.cssText='position:fixed;inset:5% 5%;overflow:auto;background:#fff;color:#17202a;border:1px solid #999;border-radius:12px;padding:20px;z-index:9002;';
  const container=panel, heading=el('h2','WhatsApp Business — Phygital 8.5'), status=el('p','Consultando...');
  const qr=el('img');qr.alt='QR de vinculación';qr.hidden=true;qr.width=240;
  const key=el('input');key.readOnly=true;key.type='password';key.autocomplete='off';key.placeholder='Clave temporal del worker';
  const reveal=el('button','Mostrar / ocultar clave');reveal.onclick=()=>key.type=key.type==='password'?'text':'password';
  const instructions=el('p','Piloto de texto: inicia el worker en una PC, escanea el QR y prueba únicamente con el contacto autorizado. No activa respuestas automáticas.');
  const start=el('button','Crear clave temporal');start.onclick=async()=>{try{const d=await api('pilot/start','POST');key.value=d.worker_key;await refresh()}catch(e){status.textContent=e.message}};
  const stop=el('button','Detener piloto');stop.onclick=async()=>{try{await api('pilot/stop','POST');key.value='';await refresh()}catch(e){status.textContent=e.message}};
  const manual=el('a','Abrir WhatsApp Web oficial');manual.href='https://web.whatsapp.com/';manual.target='_blank';manual.rel='noopener noreferrer';
  const transcript=el('div');transcript.setAttribute('role','log');transcript.style.cssText='min-height:220px;height:42vh;overflow:auto;border:1px solid #d3ded8;border-radius:12px;padding:14px;background:#edf2ee;display:flex;flex-direction:column;gap:10px';
  const input=el('textarea');input.placeholder='Mensaje al contacto de pruebas';input.maxLength=4000;
  const send=el('button','Enviar mensaje de prueba');send.disabled=true;send.onclick=async()=>{send.disabled=true;try{await api('pilot/send','POST',{text:input.value});input.value='';await refresh()}catch(e){status.textContent=e.message}};
  const exit=el('button','Cerrar');exit.onclick=close;
  const header=el('div');header.style.cssText='display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap';header.append(heading,exit);
  const connection=el('section');connection.style.cssText='border:1px solid #d3ded8;border-radius:12px;padding:14px;display:flex;flex-direction:column;gap:8px;min-width:0';
  connection.append(el('h3','Vinculación y estado'),status,instructions,manual,start,key,reveal,stop,qr);
  const chat=el('section');chat.style.cssText='display:flex;flex-direction:column;gap:10px;min-width:0';
  input.style.cssText='width:100%;box-sizing:border-box;min-height:64px;resize:vertical;border:1px solid #aaa;border-radius:8px;padding:10px';
  send.style.cssText='background:#176c50;color:white;border:0;border-radius:8px;padding:12px';
  chat.append(el('h3','Conversación de prueba'),transcript,input,send);
  const layout=el('div');layout.style.cssText='display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:16px;align-items:start';
  layout.append(connection,chat);container.append(header,layout);
  let lastTranscript='';
  document.body.append(container);
  let refreshing=false;
  async function refresh(){
   if(refreshing||panel!==container)return;
   refreshing=true;
   try{const d=await api('pilot/status');if(panel!==container)return;
    status.textContent='Estado: '+d.connection+(d.recipient?' | Prueba: '+d.recipient:'')+' | Puente Android sin cambios';
    start.disabled=!d.enabled;stop.disabled=!d.enabled;send.disabled=!d.connected;
    qr.hidden=!d.qr;if(d.qr)qr.src=d.qr;else qr.removeAttribute('src');
    const fingerprint=JSON.stringify(d.messages||[]);
    if(fingerprint!==lastTranscript){
     const labels={received:'Recibido',queued:'En cola',dispatching:'Enviando',accepted_by_client:'Aceptado por WhatsApp; entrega no confirmada',unconfirmed:'Sin confirmar'};
     const rows=(d.messages||[]).map(m=>{
      const bubble=el('div');const outgoing=m.direction==='outbound';
      bubble.style.cssText='align-self:'+(outgoing?'flex-end':'flex-start')+';max-width:85%;background:'+(outgoing?'#d9fdd3':'white')+';border-radius:12px;padding:10px 12px;overflow-wrap:anywhere;white-space:pre-wrap';
      const meta=el('small',(labels[m.status]||m.status)+' · '+new Date(m.at*1000).toLocaleTimeString());meta.style.cssText='display:block;color:#52635a;margin-top:5px';
      bubble.append(el('div',m.text),meta);return bubble;
     });
     transcript.replaceChildren(...(rows.length?rows:[el('p','Todavía no hay mensajes de prueba.')]));
     lastTranscript=fingerprint;transcript.scrollTop=transcript.scrollHeight;
    }
   }catch(e){status.textContent=e.message;send.disabled=true;qr.hidden=true}finally{refreshing=false}
  }
  await refresh();if(panel===container)timer=setInterval(refresh,3000);
 }
 async function verify(){
  if(busy)return;busy=true;
  try{const token=localStorage.getItem('phygital_token')||'';if(token!==identity){clear();identity=token}if(!token)return;await api('status');if(button)return;
   button=el('button','WhatsApp · 8.5');button.style.cssText='position:fixed;bottom:72px;right:16px;z-index:8999;width:auto;padding:12px';button.onclick=open;document.body.append(button)
  }catch(_){clear()}finally{busy=false}
 }
 setInterval(verify,5000);verify();
})();
"""
