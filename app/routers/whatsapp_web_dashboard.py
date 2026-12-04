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
  
  
  const instructions=el('p','Sesión central de prueba en Render. Escanea el QR desde WhatsApp Business. Las computadoras autorizadas comparten el mismo panel. Solo texto al contacto de prueba.');
  const start=el('button','Vincular WhatsApp');start.onclick=async()=>{try{await api('pilot/start','POST');await refresh()}catch(e){status.textContent=e.message}};
  const stop=el('button','Detener piloto');stop.onclick=async()=>{try{await api('pilot/stop','POST');await refresh()}catch(e){status.textContent=e.message}};
  const manual=el('a','Abrir WhatsApp Web oficial');manual.href='https://web.whatsapp.com/';manual.target='_blank';manual.rel='noopener noreferrer';
  const transcript=el('div');transcript.setAttribute('role','log');transcript.style.cssText='min-height:220px;height:42vh;overflow:auto;border:1px solid #d3ded8;border-radius:12px;padding:14px;background:#edf2ee;display:flex;flex-direction:column;gap:10px';
  const input=el('textarea');input.placeholder='Mensaje al contacto de pruebas';input.maxLength=4000;
  const send=el('button','Enviar mensaje');send.disabled=true;
  const exit=el('button','Cerrar');exit.onclick=close;
  const header=el('div');header.style.cssText='display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap';header.append(heading,exit);
  const connection=el('section');connection.style.cssText='border:1px solid #d3ded8;border-radius:12px;padding:14px;display:flex;flex-direction:column;gap:8px;min-width:0';
  connection.append(el('h3','Vinculación y estado'),status,instructions,manual,start,stop,qr);
  const chat=el('section');chat.style.cssText='display:flex;flex-direction:column;gap:10px;min-width:0';
  input.style.cssText='width:100%;box-sizing:border-box;min-height:64px;resize:vertical;border:1px solid #aaa;border-radius:8px;padding:10px';
  send.style.cssText='background:#176c50;color:white;border:0;border-radius:8px;padding:12px';
  const chatTitle=el('h3','Conversación de prueba'), contactLabel=el('p','Contacto autorizado pendiente');
  const quick=el('select');quick.setAttribute('aria-label','Mensaje rápido');quick.style.cssText='width:100%;padding:8px';
  for(const [label,value] of [['Mensajes rápidos',''],['Saludo de soporte','Hola, te contactamos del equipo de soporte Phygital.'],['Solicitar detalles','¿Podrías indicarnos qué problema presenta tu equipo?'],['Seguimiento','Estamos dando seguimiento a tu solicitud de soporte.']]){
   const option=el('option',label);option.value=value;quick.append(option);
  }
  quick.onchange=()=>{if(quick.value)input.value=quick.value;quick.value='';input.focus()};
  const mode=el('p','Modo manual · Bot automático pendiente de integración');
  chat.append(chatTitle,contactLabel,mode,transcript,quick,input,send);
  const list=el('section');list.style.cssText='border:1px solid #d3ded8;border-radius:12px;padding:14px;display:flex;flex-direction:column;gap:10px;min-width:0';
  const newChat=el('button','+ Nueva conversación');newChat.disabled=true;
  const search=el('input');search.placeholder='Buscar contacto';search.setAttribute('aria-label','Buscar contacto autorizado');search.style.cssText='width:100%;box-sizing:border-box;padding:9px';
  const contact=el('button','Contacto de prueba');contact.style.cssText='background:#e1f3e9;color:#174b3b;text-align:left;padding:12px';contact.disabled=true;
  const summary=el('p','Sin mensajes');summary.style.cssText='font-size:13px;overflow-wrap:anywhere';
  const noMatch=el('p','Sin coincidencias');noMatch.hidden=true;
  const filter=el('select');filter.setAttribute('aria-label','Filtro de conversaciones');
  for(const label of ['Todas','Pendientes de respuesta']){const option=el('option',label);option.value=label;filter.append(option)}
  let activeRecipient='', currentMessages=[], connected=false, draftOpen=false, sending=false;
  function updateList(){
   const last=currentMessages.at(-1);
   const matches=Boolean(activeRecipient)&&('contacto de prueba '+activeRecipient).toLowerCase().includes(search.value.trim().toLowerCase())&&(filter.value==='Todas'||last?.direction==='inbound');
   contact.hidden=!matches;summary.hidden=!matches;noMatch.hidden=matches;
   contact.textContent='Contacto de prueba · '+activeRecipient;
   summary.textContent=last?last.text.slice(0,90):'Sin mensajes';
   contact.disabled=!activeRecipient;
  }
  search.oninput=updateList;filter.onchange=updateList;
  contact.onclick=()=>{chat.hidden=false;input.focus()};
  const form=el('section');form.hidden=true;form.style.cssText='border:1px solid #b3c8bd;padding:14px;border-radius:12px;margin-bottom:12px';
  const formTitle=el('h3','Nueva conversación'), formHelp=el('p','Piloto: únicamente el contacto autorizado por el servidor. Selección de empresa, tienda y bot se habilitará al integrar el directorio.');
  const destination=el('input');destination.readOnly=true;destination.setAttribute('aria-label','Contacto autorizado');destination.style.cssText='width:100%;box-sizing:border-box;padding:8px';
  const initial=el('textarea');initial.placeholder='Mensaje inicial';initial.maxLength=4000;initial.style.cssText='width:100%;box-sizing:border-box;min-height:72px';
  const compose=el('button','Preparar mensaje'), cancel=el('button','Cancelar');
  compose.onclick=()=>{if(!activeRecipient)return;input.value=initial.value;form.hidden=true;draftOpen=false;chat.hidden=false;input.focus()};
  cancel.onclick=()=>{form.hidden=true;draftOpen=false};
  newChat.onclick=()=>{if(!activeRecipient)return;destination.value=activeRecipient;initial.value='';form.hidden=false;draftOpen=true;initial.focus()};
  form.append(formTitle,formHelp,el('label','Contacto autorizado'),destination,el('label','Mensaje inicial'),initial,compose,cancel);
  list.append(newChat,search,filter,contact,summary,noMatch,el('p','Directorio multiempresa e historial persistente: pendientes.'));
  const settings=el('details');const settingsTitle=el('summary','Configuración de WhatsApp');settingsTitle.style.cssText='cursor:pointer;font-weight:600;padding:12px 0';settings.append(settingsTitle,connection);
  const layout=el('div');layout.style.cssText='display:grid;grid-template-columns:minmax(220px,1fr) minmax(0,2fr);gap:16px;align-items:start';
  const media=window.matchMedia('(max-width:760px)');const resize=()=>{layout.style.gridTemplateColumns=media.matches?'minmax(0,1fr)':'minmax(220px,1fr) minmax(0,2fr)'};resize();
  const right=el('div');right.append(form,chat);
  layout.append(list,right);container.append(header,layout,settings);
  settings.open=true;
  send.onclick=async()=>{if(sending||!connected||!input.value.trim())return;sending=true;send.disabled=true;try{await api('pilot/send','POST',{text:input.value});input.value='';await refresh()}catch(e){status.textContent=e.message;settings.open=true}finally{sending=false;send.disabled=!connected}};
  let lastTranscript='';
  document.body.append(container);
  let refreshing=false;
  async function refresh(){
   if(refreshing||panel!==container)return;
   refreshing=true;
   try{const d=await api('pilot/status');if(panel!==container)return;
    status.textContent='Estado: '+({disabled:'Deshabilitado por seguridad',offline:'Desconectado',initializing:'Iniciando',qr:'Escanea el QR',ready:'Conectado',error:'Error de conexión'}[d.connection]||d.connection)+(d.runtime_available?'':' | Runtime pendiente')+(d.recipient?' | Prueba: '+d.recipient:'')+' | Puente Android sin cambios'+(d.diagnostic?' | Diagnóstico: '+d.diagnostic:'')+(d.exit_code!=null?' ('+d.exit_code+')':'');
    start.disabled=!d.enabled||!d.runtime_available||d.server_worker;stop.disabled=!d.enabled;connected=Boolean(d.connected);send.disabled=!connected||sending;activeRecipient=d.recipient||'';currentMessages=d.messages||[];contactLabel.textContent=activeRecipient?'Contacto autorizado: '+activeRecipient:'Inicia el puente para consultar el contacto autorizado';newChat.disabled=!activeRecipient||!connected;compose.disabled=!activeRecipient||!connected;if(draftOpen)destination.value=activeRecipient;updateList();heading.textContent='WhatsApp Business — '+(connected?'Conectado':'Phygital 8.5');if(d.qr||d.connection==='error')settings.open=true;
    qr.style.cssText='width:240px;max-width:100%;align-self:center;background:white;padding:8px';qr.hidden=!d.qr;if(d.qr)qr.src=d.qr;else qr.removeAttribute('src');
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
   }catch(e){connected=false;status.textContent=e.message;send.disabled=true;newChat.disabled=true;compose.disabled=true;qr.hidden=true;settings.open=true}finally{refreshing=false}
  }
  await refresh();if(panel===container)timer=setInterval(refresh,3000);
 }
 async function verify(){
  if(busy)return;busy=true;
  try{const token=localStorage.getItem('phygital_token')||'';if(token!==identity){clear();identity=token}if(!token)return;await api('status');if(button?.isConnected)return;
   const anchor=document.getElementById('navDiagnostics')||document.getElementById('logoutBtn');
   const sidebar=anchor?.closest('aside')||document.querySelector('aside');
   if(!sidebar)return;
   button=el('button','💬 WhatsApp');button.id='navWhatsAppPilot';button.type='button';button.onclick=open;
   if(anchor?.parentElement && sidebar.contains(anchor))anchor.before(button);else sidebar.append(button);
  }catch(_){clear()}finally{busy=false}
 }
 setInterval(verify,5000);verify();
})();
"""
