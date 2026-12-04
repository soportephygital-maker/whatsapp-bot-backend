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
  const container=panel, heading=el('h2','WhatsApp Business — Phygital'), status=el('p','Consultando...');
  const qr=el('img');qr.alt='QR de vinculación';qr.hidden=true;qr.width=240;
  const key=el('input');key.readOnly=true;key.type='password';key.autocomplete='off';key.placeholder='Clave temporal del worker';
  const reveal=el('button','Mostrar / ocultar clave');reveal.onclick=()=>key.type=key.type==='password'?'text':'password';
  const instructions=el('p','Piloto de texto: inicia el worker en una PC, escanea el QR y prueba únicamente con el contacto autorizado. No activa respuestas automáticas.');
  const start=el('button','Crear clave temporal');start.onclick=async()=>{try{const d=await api('pilot/start','POST');key.value=d.worker_key;await refresh()}catch(e){status.textContent=e.message}};
  const stop=el('button','Detener piloto');stop.onclick=async()=>{try{await api('pilot/stop','POST');key.value='';await refresh()}catch(e){status.textContent=e.message}};
  const manual=el('a','Abrir WhatsApp Web oficial');manual.href='https://web.whatsapp.com/';manual.target='_blank';manual.rel='noopener noreferrer';
  const transcript=el('div');transcript.style.cssText='height:35vh;overflow:auto;border:1px solid #aaa;padding:8px';
  const input=el('textarea');input.placeholder='Mensaje al contacto de pruebas';input.maxLength=4000;
  const send=el('button','Enviar mensaje de prueba');send.disabled=true;send.onclick=async()=>{send.disabled=true;try{await api('pilot/send','POST',{text:input.value});input.value='';await refresh()}catch(e){status.textContent=e.message}};
  const exit=el('button','Cerrar');exit.onclick=close;
  container.append(heading,status,instructions,manual,el('br'),start,key,reveal,stop,el('br'),qr,transcript,input,send,exit);
  document.body.append(container);
  let refreshing=false;
  async function refresh(){
   if(refreshing||panel!==container)return;
   refreshing=true;
   try{const d=await api('pilot/status');if(panel!==container)return;
    status.textContent='Estado: '+d.connection+(d.recipient?' | Prueba: '+d.recipient:'')+' | Puente Android sin cambios';
    start.disabled=!d.enabled;stop.disabled=!d.enabled;send.disabled=!d.connected;
    qr.hidden=!d.qr;if(d.qr)qr.src=d.qr;else qr.removeAttribute('src');
    const rows=(d.messages||[]).map(m=>el('p',(m.direction==='inbound'?'Recibido: ':'Enviado: ')+m.text+' ['+m.status+']'));
    transcript.replaceChildren(...rows);
   }catch(e){status.textContent=e.message;send.disabled=true;qr.hidden=true}finally{refreshing=false}
  }
  await refresh();timer=setInterval(refresh,3000);
 }
 async function verify(){
  if(busy)return;busy=true;
  try{const token=localStorage.getItem('phygital_token')||'';if(token!==identity){clear();identity=token}if(!token)return;await api('status');if(button)return;
   button=el('button','WhatsApp Web');button.style.cssText='position:fixed;bottom:72px;right:16px;z-index:8999;width:auto;padding:12px';button.onclick=open;document.body.append(button)
  }catch(_){clear()}finally{busy=false}
 }
 setInterval(verify,5000);verify();
})();
"""
