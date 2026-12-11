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
 let button=null,panel=null,timer=null,observer=null,identity='',busy=false,accessMode='off',releasePhotos=()=>{};
 const el=(tag,text)=>{const n=document.createElement(tag);if(text)n.textContent=text;return n};
 async function api(path,method='GET',body){
  if(['pilot/status','pilot/directory','pilot/enroll','pilot/send'].includes(path)||path.startsWith('pilot/history?'))path=path.replace('pilot/','pilot/workspace/');
  if(path==='pilot/directory/contact'&&method==='POST')path='pilot/workspace/contact';
  const token=localStorage.getItem('phygital_token')||'';
  const r=await fetch('/api/whatsapp-web/'+path,{method,cache:'no-store',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});
  if(token!==localStorage.getItem('phygital_token'))throw Error('Sesión cambiada');
  if(!r.ok){const error=await r.json().catch(()=>({}));const failure=Error(typeof error.detail==='string'?error.detail:'HTTP '+r.status);failure.status=r.status;throw failure}
  return r.json();
 }
 function close(){releasePhotos();releasePhotos=()=>{};clearInterval(timer);timer=null;observer?.disconnect();observer=null;const old=panel;panel=null;old?.remove();button?.classList.remove('ps-active');button?.removeAttribute('aria-current')}
 function clear(){close();button?.remove();button=null}
 async function open(options={}){
  if(accessMode!=='admin')return;if(panel?.isConnected){panel.dispatchEvent(new CustomEvent('wa190:select',{detail:options}));return}
  const adminView=accessMode==='admin',sendView=adminView||accessMode==='send';
  close();const host=document.getElementById('content');if(!host)return;
  panel=el('section');panel.id='phygitalWhatsAppWorkspace';panel.style.cssText='min-width:0;max-width:100%;color:inherit;display:flex;flex-direction:column;gap:14px';
  const container=panel, heading=el('h2','💬 Bandeja de atención'), status=el('p','Consultando...');
  const qr=el('img');qr.alt='QR de vinculación';qr.hidden=true;qr.width=240;
  
  
  const instructions=el('p','Sesión central de WhatsApp Business. Escanea el QR desde el teléfono. Los usuarios autorizados comparten el mismo panel y pueden iniciar conversaciones individualmente según sus permisos.');
  const start=el('button','Vincular WhatsApp');start.onclick=async()=>{try{await api('pilot/start','POST');await refresh()}catch(e){status.textContent=e.message}};
  const stop=el('button','Desconectar WhatsApp');stop.onclick=async()=>{try{await api('pilot/stop','POST');await refresh()}catch(e){status.textContent=e.message}};
  const manual=el('a','Abrir WhatsApp Web oficial');manual.href='https://web.whatsapp.com/';manual.target='_blank';manual.rel='noopener noreferrer';
  const transcript=el('div');transcript.setAttribute('role','log');transcript.style.cssText='min-height:220px;height:42vh;overflow:auto;border:1px solid var(--ps-line,#2b587f);border-radius:12px;padding:14px;background:var(--ps-bg,#071827);display:flex;flex-direction:column;gap:10px';
  const input=el('textarea');input.placeholder='Mensaje al contacto seleccionado';input.maxLength=4000;
  const send=el('button','➤ Enviar');send.disabled=true;
  const header=el('div');header.className='section-title';header.style.cssText='display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap';const connectionChip=el('span','Consultando conexión');connectionChip.className='badge';connectionChip.setAttribute('role','status');header.append(heading,connectionChip);
  const connection=el('section');connection.style.cssText='border:1px solid var(--ps-line,#2b587f);border-radius:12px;padding:14px;display:flex;flex-direction:column;gap:8px;min-width:0';
  const approval=el('section');approval.hidden=true;approval.style.cssText='border:1px solid var(--ps-line,#2b587f);border-radius:10px;padding:12px';
  const detected=el('p'), confirmNumber=el('input'), confirmLink=el('button','Autorizar cuenta vinculada'), approvalFeedback=el('p');
  confirmNumber.type='tel';confirmNumber.placeholder='Escribe el número de tu perfil de WhatsApp Business';confirmNumber.maxLength=32;confirmNumber.setAttribute('aria-label','Confirmar número de cuenta');
  let approvalId='',candidate='',approving=false,viewAccount='';
  approval.append(el('h3','Confirmación exclusiva del administrador'),detected,el('p','Verifica el número en el perfil de WhatsApp Business de la empresa. Escribe ese número para autorizar la cuenta; no se enviarán mensajes antes de la confirmación.'),confirmNumber,confirmLink,approvalFeedback);
  confirmLink.onclick=async()=>{
   if(approving||!approvalId||!confirmNumber.value.trim())return;
   approving=true;confirmLink.disabled=true;
   try{await api('pilot/approve-link','POST',{account:confirmNumber.value.trim(),approval_id:approvalId});approvalFeedback.textContent='Cuenta autorizada. Validando conexión...';confirmNumber.value='';await refresh()}catch(e){approvalFeedback.textContent=e.message}finally{approving=false;confirmLink.disabled=false}
  };
  connection.append(el('h3','Vinculación y estado'),status,instructions,manual,start,stop,qr,approval);
  const chat=el('section');chat.className='card';chat.style.cssText='display:flex;flex-direction:column;gap:10px;min-width:0;margin:0';
  input.style.cssText='width:100%;box-sizing:border-box;min-height:64px;resize:vertical;border:1px solid #aaa;border-radius:8px;padding:10px';
  send.style.cssText='background:#176c50;color:white;border:0;border-radius:8px;padding:12px';
  const chatTitle=el('h3','Conversación'), contactLabel=el('p','Contacto autorizado pendiente');
  const quick=el('select');quick.setAttribute('aria-label','Mensaje rápido');quick.style.cssText='width:100%;padding:8px';
  for(const [label,value] of [['Mensajes rápidos',''],['Saludo de soporte','Hola, te contactamos del equipo de soporte Phygital.'],['Solicitar detalles','¿Podrías indicarnos qué problema presenta tu equipo?'],['Seguimiento','Estamos dando seguimiento a tu solicitud de soporte.']]){
   const option=el('option',label);option.value=value;quick.append(option);
  }
  quick.onchange=()=>{if(quick.value)input.value=quick.value;quick.value='';input.focus()};
  const mode=el('p','Modo manual · Bot automático pendiente de integración');
  const older=el('button','Cargar mensajes anteriores');older.hidden=true;
  const deleteConversation=el('button','Eliminar historial de este contacto'), deleteAllHistory=el('button','Eliminar todos los historiales de esta cuenta');
  const deletionStatus=el('p');deletionStatus.setAttribute('role','status');
  const botState=el('p','Chatbot: consultando estado'),activateBot=el('button','🤖 Activar chatbot'),pauseBot=el('button','⏸ Pausar 8 horas'),finishBot=el('button','✓ Finalizar atención'),botFeedback=el('p');
  const botControls=el('div');botControls.style.cssText='display:flex;flex-wrap:wrap;gap:8px;align-items:center';
  botControls.append(activateBot,pauseBot,finishBot);botControls.hidden=!sendView;botFeedback.setAttribute('role','status');
  const historyTools=el('details');historyTools.append(el('summary','⚙ Administrar historial'),deleteConversation,deletionStatus);historyTools.hidden=!adminView;
  const chatHead=el('div'),chatAvatar=el('span'),chatIdentity=el('div'),showDetails=el('button','ⓘ'),chatMenu=el('details'),menuSummary=el('summary','⋮'),statusBar=el('div'),composer=el('div'),composeRow=el('div'),composeMeta=el('div'),newMessages=el('button','↓ Ir al último mensaje');
  chatHead.className='wa190-chat-head';chatAvatar.className='wa190-avatar';chatIdentity.className='wa190-ident';chatIdentity.append(chatTitle,contactLabel);showDetails.type='button';showDetails.title='Mostrar u ocultar datos del cliente';showDetails.setAttribute('aria-label',showDetails.title);
  chatMenu.className='wa190-menu';menuSummary.title='Acciones de conversación';const menuBody=el('div');menuBody.className='wa190-menu-body';menuBody.append(botControls,historyTools);chatMenu.append(menuSummary,menuBody);chatMenu.hidden=!sendView&&!adminView;chatHead.append(chatAvatar,chatIdentity,showDetails,chatMenu);
  container.addEventListener('click',e=>{if(chatMenu.open&&!chatMenu.contains(e.target))chatMenu.open=false});
  statusBar.className='wa190-statusbar';statusBar.append(botState);composer.className='wa190-composer';composeRow.className='wa190-compose-row';composeMeta.className='wa190-compose-meta';composeMeta.append(mode,botFeedback);
  composeRow.append(input,send);composer.append(quick,composeRow,composeMeta);transcript.classList.add('wa190-transcript');newMessages.className='wa190-jump';newMessages.hidden=true;newMessages.onclick=()=>{transcript.scrollTop=transcript.scrollHeight;newMessages.hidden=true};
  transcript.addEventListener('scroll',()=>{if(transcript.scrollHeight-transcript.scrollTop-transcript.clientHeight<70)newMessages.hidden=true});
  chat.append(chatHead,statusBar,older,transcript,newMessages,composer);chat.classList.add('wa190-chat');
  const list=el('section');list.className='card';list.style.cssText='border:1px solid var(--ps-line,#2b587f);border-radius:12px;padding:14px;display:flex;flex-direction:column;gap:10px;min-width:0';
  const newChat=el('button','+ Nuevo chat');newChat.disabled=true;
  const search=el('input');search.placeholder='🔎 Nombre, empresa, tienda o teléfono';search.setAttribute('aria-label','Buscar contacto autorizado');search.style.cssText='width:100%;box-sizing:border-box;padding:9px';
  const contactsList=el('div');contactsList.style.cssText='display:flex;flex-direction:column;gap:8px;max-height:55vh;overflow:auto';
  const filter=el('select');filter.setAttribute('aria-label','Filtro de conversaciones');
  for(const label of ['Todas','Esperando asesor','En atención humana','Pendientes de respuesta','Chatbot activo','Pausadas','Finalizadas']){const option=el('option',label);option.value=label;filter.append(option)}
  let activeRecipient='', currentMessages=[], contacts=[], connected=false, sending=false, botEnabled=false, botBusy=false;
  let historyRows=[], historyFor='', nextBefore=null, historyLoading=false, historyRevision='', historyGeneration=0, deletingHistory=false;
  const canSend=()=>sendView&&connected&&contacts.some(c=>c.phone===activeRecipient&&c.can_send&&(c.bot_mode!=='human'||c.owned_by_me));
  const drafts=new Map(),noteDrafts=new Map();let lastList='',lastNotes='';
  function nameOf(c){return c?.name&&c.name!=='Contacto archivado'?c.name:(c?.phone?'+'+c.phone:'Conversación')}
  function initials(c){return String(nameOf(c)).replace(/^\+/,'').split(/\s+/).slice(0,2).map(x=>x[0]).join('').toUpperCase()}
  function contactTitle(c){return [c.name,c.company,c.store,c.position].filter(Boolean).join(' · ')}
  function draftKey(phone=activeRecipient){return viewAccount+':'+phone}
  function rememberDraft(){if(activeRecipient&&viewAccount){drafts.set(draftKey(),input.value);noteDrafts.set(draftKey(),noteInput.value)}}
  function restoreDraft(){input.value=drafts.get(draftKey())||'';noteInput.value=noteDrafts.get(draftKey())||''}
  function smallTime(at){return at?new Date(at*1000).toLocaleTimeString('es-MX',{hour:'2-digit',minute:'2-digit'}):''}
  function selectContact(phone){
   if(sending||phone===activeRecipient)return;
   rememberDraft();activeRecipient=phone;caseData=null;restoreDraft();caseFeedback.textContent='';resetHistory();renderChat();updateList();loadHistory().catch(showHistoryError);loadCase();
  }
  const stateNames={human:'Esperando asesor',assigned:'En atención humana',auto:'Chatbot activo',timed:'Pausada 8 horas',closed:'Finalizada',new:'Sin iniciar'};
  const stateColors={human:'#f2b940',assigned:'#2196ff',auto:'#18c788',timed:'#8b5cf6',closed:'#8eacc8',new:'#8eacc8'};
  const summary=el('div');summary.className='wa-summary';const tabs=el('div');tabs.className='wa190-filters';
  const filterLabels={'Todas':'Todas','Esperando asesor':'Pendientes','En atención humana':'Humanas','Chatbot activo':'Chatbot','Pausadas':'Pausadas','Finalizadas':'Finalizadas','Pendientes de respuesta':'Sin respuesta'};
  for(const [value,label] of Object.entries(filterLabels)){const b=el('button',label);b.type='button';b.dataset.filter=value;b.onclick=()=>{filter.value=value;updateList()};tabs.append(b)}
  function visibleState(c){return c.bot_mode==='human'&&c.owner_id?'assigned':c.bot_mode==='auto'&&!botEnabled?'new':(c.bot_mode||'new')}
  function updateList(){
   const counts={Todas:contacts.length,'Esperando asesor':contacts.filter(c=>visibleState(c)==='human').length,'En atención humana':contacts.filter(c=>visibleState(c)==='assigned').length,'Chatbot activo':contacts.filter(c=>visibleState(c)==='auto').length,'Pausadas':contacts.filter(c=>visibleState(c)==='timed').length,'Finalizadas':contacts.filter(c=>visibleState(c)==='closed').length};
   const kpis=[['Esperando asesor','⚑',counts['Esperando asesor']],['En atención humana','👤',counts['En atención humana']],['Chatbot activo','🤖',counts['Chatbot activo']],['Finalizadas','✓',counts.Finalizadas]];
   if(!summary.children.length){for(const [label,icon] of kpis){const card=el('button');card.type='button';card.className='wa-kpi';card.dataset.filter=label;card.append(el('span',icon),el('strong','0'),el('small',label));card.onclick=()=>{filter.value=label;updateList()};summary.append(card)}}
   kpis.forEach(([label,icon,n],i)=>{const card=summary.children[i];card.querySelector('strong').textContent=String(n);card.setAttribute('aria-label',label+': '+n);card.classList.toggle('active',filter.value===label)});
   counts['Pendientes de respuesta']=contacts.filter(c=>{const last=[...currentMessages].reverse().find(m=>m.recipient===c.phone);return last?.direction==='inbound'}).length;
   for(const b of tabs.children){b.textContent=filterLabels[b.dataset.filter]+' · '+(counts[b.dataset.filter]??0);b.classList.toggle('active',b.dataset.filter===filter.value);b.setAttribute('aria-pressed',String(b.dataset.filter===filter.value))}
   const latest=new Map();for(const m of currentMessages)latest.set(m.recipient,m);
   const matches=contacts.filter(c=>{
    const last=latest.get(c.phone),state=visibleState(c),choice=filter.value;
    const hit=choice==='Todas'||choice==='Pendientes de respuesta'&&last?.direction==='inbound'||choice==='Esperando asesor'&&state==='human'||choice==='En atención humana'&&state==='assigned'||choice==='Chatbot activo'&&state==='auto'||choice==='Pausadas'&&state==='timed'||choice==='Finalizadas'&&state==='closed';
    return hit&&(contactTitle(c)+' '+c.phone+' '+(c.company_name||'')+' '+(c.store_name||'')+' '+(c.ticket_code||'')+' '+(c.owner_name||'')).toLowerCase().includes(search.value.trim().toLowerCase());
   }).sort((a,b)=>Number(visibleState(b)==='human')-Number(visibleState(a)==='human')||Number(latest.get(b.phone)?.at||0)-Number(latest.get(a.phone)?.at||0));
   const listKey=JSON.stringify([matches,activeRecipient,sending,filter.value,currentMessages]);if(listKey===lastList)return;lastList=listKey;
   const scroll=contactsList.scrollTop;
   const rows=matches.map(c=>{
    const item=el('button');item.type='button';item.className='wa-contact'+(c.phone===activeRecipient?' wa-selected':'');
    item.setAttribute('aria-pressed',String(c.phone===activeRecipient));
    const state=visibleState(c),last=latest.get(c.phone);
    const avatar=el('span',initials(c));avatar.className='wa190-avatar';
    const body=el('div');body.className='wa190-contact-body';const top=el('div');top.className='wa190-contact-top';
    const title=el('strong',nameOf(c)),time=el('small',smallTime(last?.at));top.append(title,time);
    const info=el('small',[c.company_name||c.company,c.store_name||c.store].filter(Boolean).join(' · ')||'Por identificar'),badge=el('span','● '+(stateNames[state]||'Sin iniciar'));badge.className='wa-state';badge.style.color=stateColors[state]||stateColors.new;
    const preview=el('small',last?String(last.text||'').slice(0,100):'Sin mensajes recientes');preview.className='wa-preview';
    body.append(top,info,preview,badge);if(c.owner_name)body.append(el('small','👤 '+c.owner_name));if(c.priority&&c.priority!=='normal')body.append(el('small','⚠ '+c.priority));item.append(avatar,body);item.onclick=()=>selectContact(c.phone);item.disabled=sending;return item;
   });
   contactsList.replaceChildren(...(rows.length?rows:[el('p','Sin conversaciones coincidentes')]));contactsList.scrollTop=scroll;
  }
  search.oninput=updateList;filter.onchange=updateList;
  const casePanel=el('section');casePanel.className='wa-case wa190-details';let detailsOpen=true;
  const caseSummary=el('div'),caseInfo=el('div'),caseActions=el('div'),caseNotes=el('div'),caseFeedback=el('p'),caseClose=el('button','×');caseSummary.className='wa190-detail-head';caseClose.type='button';caseClose.setAttribute('aria-label','Cerrar datos del cliente');caseSummary.append(el('h3','Datos del cliente'),caseClose);
  const take=el('button','👤 Tomar conversación'),assign=el('button','Asignar asesor'),assignees=el('select'),priority=el('select'),noteInput=el('textarea'),addNote=el('button','Guardar nota interna');
  const notesToggle=el('details');notesToggle.append(el('summary','📝 Notas internas'),caseNotes,noteInput,addNote);
  noteInput.placeholder='Nota interna (no se envía al cliente)';noteInput.maxLength=1000;
  for(const [value,label] of [['normal','Normal'],['alta','Alta'],['critica','Crítica']]){const o=el('option',label);o.value=value;priority.append(o)}
  caseActions.append(el('label','Prioridad'),priority,assignees,assign);take.className='wa190-primary';statusBar.append(take);
  casePanel.append(caseSummary,caseInfo,caseActions,notesToggle,caseFeedback);
  let caseRequest=0,caseData=null,caseDataRecipient='',caseDataAccount='';
  async function loadCase(){
   const account=viewAccount,recipient=activeRecipient,request=++caseRequest;
   if(!account||!recipient)return;
   try{
    const d=await api('pilot/workspace/case?account='+encodeURIComponent(account)+'&recipient='+encodeURIComponent(recipient));
    if(panel!==container||!container.isConnected||request!==caseRequest||recipient!==activeRecipient||account!==viewAccount)return;
    caseData=d;caseDataRecipient=recipient;caseDataAccount=account;renderCase();
   }catch(e){if(panel===container&&container.isConnected&&request===caseRequest){caseData=null;caseFeedback.textContent=e.message;renderCase()}}
  }
  async function caseUpdate(action,extra={}){
   if(!sendView||!activeRecipient||!viewAccount)return;
   const recipient=activeRecipient,account=viewAccount;
   try{
    await api('pilot/workspace/case','PUT',{account,recipient,action,...extra});
    if(panel!==container||recipient!==activeRecipient||account!==viewAccount)return;
    if(action==='note'){noteInput.value='';noteDrafts.delete(draftKey())}
    caseFeedback.textContent='Cambios guardados';await refresh();await loadCase();
   }catch(e){caseFeedback.textContent=e.message}
  }
  take.onclick=()=>caseUpdate('claim');
  assign.onclick=()=>{if(assignees.value&&confirm('¿Asignar esta conversación al asesor seleccionado?'))caseUpdate('assign',{owner_id:Number(assignees.value)})};
  priority.onchange=()=>caseUpdate('priority',{priority:priority.value});
  addNote.onclick=()=>{if(noteInput.value.trim())caseUpdate('note',{text:noteInput.value.trim()})};
  notesToggle.ontoggle=()=>{if(notesToggle.open)loadCase()};
  function renderCase(){
   if(panel!==container||!container.isConnected)return;
   const c=contacts.find(c=>c.phone===activeRecipient);
   casePanel.hidden=!c;if(!c)return;
   const infoKey=JSON.stringify([c.phone,c.name,c.company_name,c.company,c.store_name,c.store,c.ticket_code,c.owner_name,c.position]);
   if(caseInfo.dataset.key!==infoKey){caseInfo.dataset.key=infoKey;const profile=el('div');profile.className='wa190-profile';const avatar=el('span',initials(c));avatar.className='wa190-avatar';profile.append(avatar,el('strong',nameOf(c)),el('small','+'+c.phone));caseInfo.replaceChildren(profile);
    for(const [label,value] of [['Empresa',c.company_name||c.company],['Tienda',c.store_name||c.store],['Ticket',c.ticket_code],['Asesor responsable',c.owner_name],['Puesto',c.position]]){const field=el('div');field.className='wa190-field';field.append(el('small',label),el('strong',value||(label==='Asesor responsable'?'Sin asignar':'Por identificar')));caseInfo.append(field)}
   }
   take.hidden=!sendView||c.bot_mode!=='human'||Boolean(c.owner_id);
   assign.hidden=assignees.hidden=!adminView||c.bot_mode!=='human';
   const info=caseDataRecipient===activeRecipient&&caseDataAccount===viewAccount?caseData:null;
   const choices=info?.assignees||[];
   if(assignees.dataset.contact!==activeRecipient||assignees.options.length!==choices.length+1){
    assignees.dataset.contact=activeRecipient;assignees.replaceChildren(el('option','Selecciona asesor'));assignees.options[0].value='';
    for(const u of choices){const option=el('option',u.name);option.value=String(u.id);assignees.append(option)}
   }
   assign.disabled=!choices.length;
   if(document.activeElement!==priority)priority.value=c.priority||'normal';priority.disabled=!sendView||Boolean(c.owner_id&&!c.owned_by_me);
   noteInput.hidden=addNote.hidden=!sendView||Boolean(c.owner_id&&!c.owned_by_me);
   const notes=info?.notes||[];
   const notesKey=JSON.stringify([activeRecipient,notes]);if(notesKey!==lastNotes){lastNotes=notesKey;caseNotes.replaceChildren(...(notes.length?notes.map(n=>{const row=el('div');row.className='wa-note';row.append(el('strong',n.author+' · '+new Date(n.at*1000).toLocaleString()),el('p',n.text));return row}):[el('p','Sin notas internas')]))}
  }
  const form=el('section');form.hidden=true;form.style.cssText='border:1px solid var(--ps-line,#2b587f);padding:14px;border-radius:12px;margin-bottom:12px';
  const formTitle=el('h3','Nueva conversación'), formHelp=el('p','Selecciona un contacto del directorio para iniciar una conversación de trabajo. No se enviará nada hasta pulsar Enviar mensaje. Contacta únicamente a personas que hayan autorizado recibir mensajes.');
  const destination=el('select');destination.setAttribute('aria-label','Contacto del directorio');destination.style.cssText='width:100%;padding:8px';
  const initial=el('textarea');initial.placeholder='Mensaje inicial';initial.maxLength=4000;initial.style.cssText='width:100%;box-sizing:border-box;min-height:72px';
  const compose=el('button','Preparar mensaje'), cancel=el('button','Cancelar'), formStatus=el('p');
  let directoryRows=[];
  function populateDirectory(){
   const selected=destination.value;destination.replaceChildren();
   const empty=el('option','Selecciona un contacto');empty.value='';destination.append(empty);
   for(const c of directoryRows){const o=el('option',contactTitle(c)+' · '+c.phone);o.value=String(c.id);destination.append(o)}
   if(directoryRows.some(c=>String(c.id)===selected))destination.value=selected;
  }
  async function loadDirectory(){const d=await api('pilot/directory');directoryRows=d.contacts||[];populateDirectory()}
  compose.onclick=async()=>{
   if(!sendView||!connected||!destination.value||sending)return;
   compose.disabled=true;formStatus.textContent='Habilitando contacto...';
   try{
    const d=await api('pilot/enroll','POST',{contact_id:Number(destination.value)});
    if(panel!==container)return;
    contacts=contacts.filter(c=>c.phone!==d.contact.phone);contacts.push({...d.contact,can_send:true});
    rememberDraft();activeRecipient=d.contact.phone;input.value=initial.value;caseData=null;noteInput.value='';resetHistory();form.hidden=true;renderChat();updateList();input.focus();await refresh();
   }catch(e){formStatus.textContent=e.message}finally{compose.disabled=!sendView||!connected}
  };
  cancel.onclick=()=>{form.hidden=true;};
  newChat.onclick=async()=>{if(!sendView)return;editor.hidden=true;form.hidden=false;initial.value='';formStatus.textContent='Cargando directorio...';try{await loadDirectory();formStatus.textContent=directoryRows.length?'':'No hay contactos en el directorio. Importa Excel.'}catch(e){formStatus.textContent=e.message}};
  form.append(formTitle,formHelp,el('label','Contacto del directorio'),destination,el('label','Mensaje inicial'),initial,compose,cancel,formStatus);
  const directoryPanel=el('details'), directoryTitle=el('summary','Directorio Excel');directoryTitle.style.cssText='cursor:pointer;font-weight:600';
  const file=el('input');file.type='file';file.accept='.xlsx';file.style.cssText='width:100%';
  const upload=el('button','Importar directorio (.xlsx)'), uploadStatus=el('p');
  const download=el('button','Descargar plantilla Excel');
  download.onclick=async()=>{
   download.disabled=true;
   try{
    const token=localStorage.getItem('phygital_token')||'';
    const response=await fetch('/api/whatsapp-web/pilot/directory/template',{headers:{Authorization:'Bearer '+token},cache:'no-store'});
    if(!response.ok||token!==localStorage.getItem('phygital_token'))throw Error('No se pudo descargar la plantilla');
    const url=URL.createObjectURL(await response.blob()), a=el('a');a.href=url;a.download='Directorio_Phygital.xlsx';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
   }catch(e){uploadStatus.textContent=e.message}finally{download.disabled=false}
  };
  upload.onclick=async()=>{
   if(!file.files?.length)return;upload.disabled=true;
   try{
    const token=localStorage.getItem('phygital_token')||'', data=new FormData();data.append('file',file.files[0]);
    const response=await fetch('/api/whatsapp-web/pilot/directory/import',{method:'POST',headers:{Authorization:'Bearer '+token},body:data});
    if(token!==localStorage.getItem('phygital_token'))throw Error('Sesión cambiada');
    const d=await response.json();if(!response.ok)throw Error(typeof d.detail==='string'?d.detail:'No se pudo importar');
    uploadStatus.textContent='Importados: '+d.imported+' · Total: '+d.total+'. Ningún contacto se habilitó para envío.';
    file.value='';await loadDirectory();
   }catch(e){uploadStatus.textContent=e.message}finally{upload.disabled=false}
  };
  const newContact=el('button','+ Nuevo contacto');newContact.type='button';
  const manage=el('details'), manageTitle=el('summary','Administrar contactos');manageTitle.style.cssText='cursor:pointer;font-weight:600';
  const manageSearch=el('input');manageSearch.placeholder='Buscar nombre, empresa, tienda o número';manageSearch.setAttribute('aria-label','Buscar en directorio');manageSearch.style.cssText='width:100%;box-sizing:border-box;padding:8px';
  const managedList=el('div');managedList.style.cssText='display:flex;flex-direction:column;gap:8px;max-height:40vh;overflow:auto';
  const manageStatus=el('p'), reloadDirectory=el('button','Actualizar directorio');
  let managedRows=[],protectedPhone='',editingPhone='',contactBusy=false;
  const editor=el('section');editor.hidden=true;editor.style.cssText='border:1px solid var(--ps-line,#2b587f);border-radius:12px;padding:14px;margin-bottom:12px';
  const editorTitle=el('h3','Nuevo contacto'), editorStatus=el('p');editorStatus.setAttribute('role','status');
  const fields={};
  for(const [key,label,placeholder,max] of [['phone','Número de WhatsApp *','10 dígitos o +52…',32],['name','Nombre *','Nombre completo',160],['company','Empresa','Empresa (opcional)',160],['store','Tienda *','Nombre o número de sucursal',160],['position','Puesto *','Gerente, supervisor, encargado…',160],['notes','Notas adicionales','Información especial (opcional)',1000]]){
   const field=el(key==='notes'?'textarea':'input');field.placeholder=placeholder;field.maxLength=max;field.style.cssText='width:100%;box-sizing:border-box;margin:4px 0 12px;padding:8px';field.setAttribute('aria-label',label);if(key==='phone')field.type='tel';fields[key]=field;editor.append(el('label',label),field);
  }
  const saveContact=el('button','Guardar contacto'), saveAndChat=el('button','Guardar e iniciar conversación'), cancelEditor=el('button','Cancelar');
  editor.prepend(editorTitle);editor.append(saveContact,saveAndChat,cancelEditor,editorStatus);
  function openEditor(row){
   if(contactBusy||sending)return;
   editingPhone=row?.phone||'';editorTitle.textContent=editingPhone?'Editar contacto':'Nuevo contacto';editorStatus.textContent='';
   for(const [key,field] of Object.entries(fields))field.value=row?.[key]||'';
   fields.phone.readOnly=Boolean(editingPhone);
   saveAndChat.hidden=Boolean(row&&!row.active);editor.hidden=false;form.hidden=true;fields[editingPhone?'name':'phone'].focus();
  }
  newContact.onclick=()=>{if(sendView)openEditor()};
  cancelEditor.onclick=()=>{if(!contactBusy)editor.hidden=true};
  function renderManaged(){
   const needle=manageSearch.value.trim().toLowerCase();
   const rows=managedRows.filter(c=>(contactTitle(c)+' '+c.phone).toLowerCase().includes(needle));
   managedList.replaceChildren(...rows.map(c=>{
    const item=el('div');item.style.cssText='border:1px solid var(--ps-line,#2b587f);border-radius:8px;padding:8px;overflow-wrap:anywhere';
    const title=el('strong',contactTitle(c)+' · '+c.phone);
    const state=el('p',c.active?'Activo':'Desactivado · historial conservado');
    const edit=el('button','Editar');edit.onclick=()=>openEditor(c);edit.disabled=contactBusy;
    const toggle=el('button',c.active?'Desactivar':'Reactivar');toggle.disabled=contactBusy||c.phone===protectedPhone;
    toggle.onclick=async()=>{
     if(contactBusy||!window.confirm((c.active?'Desactivar':'Reactivar')+' '+c.name+'? No se elimina el historial.'))return;
     contactBusy=true;renderManaged();
     try{
      const d=await api('pilot/directory/contact/'+encodeURIComponent(c.phone)+'/active','PUT',{active:!c.active});
      manageStatus.textContent=d.contact.active?'Contacto reactivado. Requiere autorización individual para conversar.':'Contacto desactivado; historial conservado.';
      if(adminView)await loadManaged();await loadDirectory();await refresh();
     }catch(e){manageStatus.textContent=e.message}finally{contactBusy=false;renderManaged()}
    };
    const remove=el('button','Eliminar del directorio');remove.className='danger';remove.disabled=contactBusy||c.phone===protectedPhone;
    remove.onclick=async()=>{
     if(contactBusy)return;
     const confirmation=window.prompt('Eliminar '+c.name+' del directorio de WhatsApp. Se conservará su historial y los datos de otros módulos. Escribe ELIMINAR.');
     if(confirmation!=='ELIMINAR')return;
     contactBusy=true;renderManaged();
     try{
      await api('pilot/directory/contact/'+encodeURIComponent(c.phone)+'/delete','POST',{confirmation});
      manageStatus.textContent='Contacto eliminado del directorio de WhatsApp; historial conservado.';
      if(editingPhone===c.phone)editor.hidden=true;
      await loadManaged();await loadDirectory();await refresh();
     }catch(e){manageStatus.textContent=e.message}finally{contactBusy=false;renderManaged()}
    };
    item.append(title,state,edit,toggle,remove);return item;
   }),...(rows.length?[]:[el('p','Sin contactos coincidentes')]));
  }
  async function loadManaged(){const d=await api('pilot/directory/manage');managedRows=d.contacts||[];protectedPhone=d.protected_phone||'';renderManaged()}
  manageSearch.oninput=renderManaged;
  reloadDirectory.onclick=()=>loadManaged().catch(e=>{manageStatus.textContent=e.message});
  manage.ontoggle=()=>{if(manage.open)reloadDirectory.onclick()};
  manage.append(manageTitle,manageSearch,reloadDirectory,managedList,manageStatus);
  async function persistContact(startConversation){
   if(contactBusy||sending)return;
   const data=Object.fromEntries(Object.entries(fields).map(([k,v])=>[k,v.value.trim()]));
   if(!data.phone||!data.name||!data.store||!data.position){editorStatus.textContent='Completa número, nombre, tienda y puesto.';return}
   contactBusy=true;saveContact.disabled=true;saveAndChat.disabled=true;
   try{
    const d=await api('pilot/directory/contact'+(editingPhone?'/'+encodeURIComponent(editingPhone):''),editingPhone?'PUT':'POST',data);
    editorStatus.textContent='Contacto guardado.';
    editingPhone=d.contact.phone;fields.phone.readOnly=true;
    await loadDirectory();if(manage.open)await loadManaged();
    if(startConversation){
     if(!connected||!d.contact.active){editorStatus.textContent='Guardado. Conecta WhatsApp y selecciona un contacto activo para iniciar.';return}
     editor.hidden=true;form.hidden=false;destination.value=String(d.contact.id);initial.value='';formStatus.textContent='Prepara el mensaje para iniciar la conversación.';initial.focus();
    }
    await refresh();
   }catch(e){editorStatus.textContent=e.message}finally{contactBusy=false;saveContact.disabled=false;saveAndChat.disabled=false;renderManaged()}
  }
  saveContact.onclick=()=>persistContact(false);
  saveAndChat.onclick=()=>persistContact(true);
  const exportDirectory=el('button','Exportar directorio actualizado');
  exportDirectory.onclick=async()=>{
   exportDirectory.disabled=true;
   try{
    const token=localStorage.getItem('phygital_token')||'';
    const response=await fetch('/api/whatsapp-web/pilot/directory/export',{headers:{Authorization:'Bearer '+token},cache:'no-store'});
    if(!response.ok||token!==localStorage.getItem('phygital_token'))throw Error('No se pudo exportar');
    const url=URL.createObjectURL(await response.blob()), a=el('a');a.href=url;a.download='Directorio_Phygital_Actual.xlsx';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
   }catch(e){uploadStatus.textContent=e.message}finally{exportDirectory.disabled=false}
  };
  directoryPanel.append(directoryTitle,el('p','Encabezados: Número, Tienda, Puesto, Nombre, Notas. Máximo 2 MB. Las notas son opcionales.'),download,file,upload,exportDirectory,uploadStatus);
  deleteAllHistory.className='danger';const listHead=el('div'),listTitle=el('div');listHead.className='wa190-list-head';listTitle.className='wa190-list-title';listTitle.append(el('h3','Conversaciones'),newChat);newChat.className='wa190-primary';listHead.append(listTitle,search,tabs,newContact);filter.hidden=true;list.append(listHead,filter,contactsList);list.classList.add('wa190-list');contactsList.classList.add('wa190-contacts');
  const alerts=el('details'),alertsTitle=el('summary','Alertas de funcionamiento');alertsTitle.style.cssText='cursor:pointer;font-weight:600;padding:12px 0';
  const alertInfo=el('p','Alertas únicamente al número de prueba. Si el puente se desconecta, los avisos quedan pendientes hasta recuperar la conexión. No confirma entrega ni lectura.');
  const alertTarget=el('p','Consultando configuración...'),alertToggle=el('button','Activar alertas'),alertRefresh=el('button','Actualizar alertas'),alertList=el('div'),alertFeedback=el('p');
  let alertsEnabled=false,alertBusy=false,alertAt=0;
  alertToggle.disabled=true;alertList.style.cssText='display:grid;gap:8px;max-height:36vh;overflow:auto';alertFeedback.setAttribute('role','status');
  function drawAlerts(d){
   alertsEnabled=Boolean(d.enabled);alertTarget.textContent='Número de prueba: +'+d.recipient+' · '+(alertsEnabled?'Alertas activadas':'Alertas desactivadas');
   alertToggle.textContent=alertsEnabled?'Desactivar alertas':'Activar alertas';alertToggle.disabled=alertBusy||(!alertsEnabled&&!connected);
   const labels={pending:'Pendiente de conexión',queued:'En cola',dispatching:'Enviando',accepted_by_client:'Aceptada por WhatsApp',unconfirmed:'Sin confirmar',cancelled:'Cancelada'};
   alertList.replaceChildren(...(d.events||[]).map(e=>{const box=el('div');box.className='card';box.style.cssText='margin:0;padding:8px';box.append(el('strong',e.description),el('p',new Date(e.at*1000).toLocaleString()+' · '+(labels[e.status]||e.status)));return box}));
   if(!d.events?.length)alertList.append(el('p','No hay alertas registradas.'));
  }
  async function loadAlerts(){
   if(alertBusy||panel!==container)return;
   alertAt=Date.now();
   try{const d=await api('pilot/alerts');if(panel===container)drawAlerts(d)}catch(e){alertFeedback.textContent=e.message;alertToggle.disabled=true}
  }
  alertRefresh.onclick=loadAlerts;
  alerts.ontoggle=()=>{if(alerts.open)loadAlerts()};
  alertToggle.onclick=async()=>{
   if(alertBusy||(!alertsEnabled&&!connected))return;
   if(!alertsEnabled&&!window.confirm('¿Activar avisos automáticos al número de prueba autorizado?'))return;
   alertBusy=true;alertToggle.disabled=true;
   try{const d=await api('pilot/alerts','PUT',{enabled:!alertsEnabled});if(panel===container){drawAlerts(d);alertFeedback.textContent='Configuración guardada.'}}
   catch(e){alertFeedback.textContent=e.message}finally{alertBusy=false;alertToggle.disabled=!alertsEnabled&&!connected}
  };
  const deleteAlerts=el('button','Eliminar registro de alertas');deleteAlerts.className='danger';
  deleteAlerts.onclick=async()=>{
   if(alertBusy)return;const confirmation=window.prompt('Eliminar las alertas guardadas de esta cuenta, incluidas las pendientes. No elimina los mensajes de las conversaciones. Escribe ELIMINAR.');
   if(confirmation!=='ELIMINAR')return;
   alertBusy=true;deleteAlerts.disabled=true;
   try{const d=await api('pilot/alerts/delete-history','POST',{confirmation});alertFeedback.textContent='Alertas eliminadas: '+d.deleted}
   catch(e){alertFeedback.textContent=e.message}finally{alertBusy=false;deleteAlerts.disabled=false;await loadAlerts()}
  };
  alerts.append(alertsTitle,alertInfo,alertTarget,alertToggle,alertRefresh,deleteAlerts,alertFeedback,alertList);
  const permissions=el('details'),permissionsTitle=el('summary','Permisos de WhatsApp por usuario'),permissionsList=el('div'),permissionsFeedback=el('p'),reloadPermissions=el('button','Actualizar usuarios');
  permissionsTitle.style.cssText='cursor:pointer;font-weight:600;padding:12px 0';
  permissionsList.style.cssText='display:grid;gap:8px';
  permissions.append(permissionsTitle,el('p','Bandeja central compartida. Solo usuarios activos con acceso a todas las empresas pueden ser habilitados. Solo admin puede cambiar estos permisos.'),reloadPermissions,permissionsFeedback,permissionsList);
  async function loadPermissions(){
   if(!adminView||panel!==container)return;
   try{
    const d=await api('pilot/workspace/users');
    if(panel!==container)return;
    permissionsList.replaceChildren(...d.users.map(u=>{
     const card=el('div');card.className='card';card.style.cssText='margin:0;padding:10px';
     const choice=el('select');for(const [value,label] of [['off','Desactivado'],['read','Solo lectura'],['send','Ver, responder e iniciar conversaciones']]){const o=el('option',label);o.value=value;choice.append(o)}
     choice.value=u.mode==='off'?'off':u.mode;choice.disabled=!u.active||!u.scope_ok;
     const save=el('button','Guardar permiso');save.disabled=choice.disabled;
     save.onclick=async()=>{save.disabled=true;try{await api('pilot/workspace/users/'+u.id,'PUT',{mode:choice.value});permissionsFeedback.textContent='Permiso actualizado: '+u.username;await loadPermissions()}catch(e){permissionsFeedback.textContent=e.message;save.disabled=false}};
     card.append(el('strong',u.username+' · '+u.role),el('p',!u.active?'Cuenta inactiva':!u.scope_ok?'Acceso limitado a empresas: bandeja compartida no disponible':'Acceso actual: '+choice.options[choice.selectedIndex].textContent),choice,save);
     if(choice.disabled&&u.configured_mode!=='off'){const revoke=el('button','Retirar permiso');revoke.onclick=async()=>{revoke.disabled=true;try{await api('pilot/workspace/users/'+u.id,'PUT',{mode:'off'});await loadPermissions()}catch(e){permissionsFeedback.textContent=e.message;revoke.disabled=false}};card.append(revoke)}
     return card;
    }));
   }catch(e){permissionsFeedback.textContent=e.message}
  }
  reloadPermissions.onclick=loadPermissions;permissions.ontoggle=()=>{if(permissions.open)loadPermissions()};
  const botSettings=el('details'),botSettingsTitle=el('summary','Chatbot · Empresas seleccionadas'),botEnable=el('input'),botCompanies=el('div'),botSave=el('button','Guardar configuración del chatbot'),botConfigFeedback=el('p');
  botEnable.type='checkbox';botEnable.style.cssText='width:auto';const botEnableLabel=el('label');botEnableLabel.append(botEnable,document.createTextNode(' Activar chatbot de WhatsApp Web'));
  botSettings.append(botSettingsTitle,el('p','El cliente que inicia la conversación recibe el flujo de las empresas seleccionadas. Si iniciamos desde Phygital, el chatbot permanece en pausa 8 horas. No se envían mensajes de bienvenida sin un mensaje entrante. Desactiva la respuesta automática del puente Android si usa la misma cuenta para evitar respuestas duplicadas.'),botEnableLabel,botCompanies,botSave,botConfigFeedback);
  let configAccount='', configLoaded=false;
  async function loadBotConfig(){
   if(!adminView||panel!==container)return;
   try{const d=await api('pilot/bot/config');if(panel!==container)return;
    configAccount=d.account;configLoaded=true;botEnable.checked=d.enabled;
    botCompanies.replaceChildren(...d.companies.map(c=>{const label=el('label');label.style.cssText='display:flex;align-items:center;gap:8px;margin:8px 0';const cb=el('input');cb.type='checkbox';cb.style.width='auto';cb.value=String(c.id);cb.checked=d.company_ids.includes(c.id);label.append(cb,document.createTextNode(c.name));return label}));
    botConfigFeedback.textContent=d.enabled?'Chatbot habilitado':'Chatbot deshabilitado';
   }catch(e){botConfigFeedback.textContent=e.message}
  }
  botSettings.ontoggle=()=>{if(botSettings.open)loadBotConfig()};
  botSave.onclick=async()=>{
   if(!configLoaded||configAccount!==viewAccount){botConfigFeedback.textContent='Actualiza la configuración de la cuenta.';return}
   const company_ids=Array.from(botCompanies.querySelectorAll('input:checked')).map(n=>Number(n.value));
   if(botEnable.checked&&!company_ids.length){botConfigFeedback.textContent='Selecciona al menos una empresa.';return}
   if(botEnable.checked&&!window.confirm('¿Activar respuestas automáticas para mensajes entrantes de esta cuenta? Confirma que el chatbot Android no responderá desde la misma cuenta.'))return;
   botSave.disabled=true;
   try{await api('pilot/bot/config','PUT',{enabled:botEnable.checked,company_ids,account:configAccount});await loadBotConfig();await refresh()}catch(e){botConfigFeedback.textContent=e.message}finally{botSave.disabled=false}
  };
  async function changeBotMode(next){
   if(!sendView||botBusy||!activeRecipient||!viewAccount)return;
   const account=viewAccount,recipient=activeRecipient;
   if(next==='closed'&&!window.confirm('¿Finalizar esta conversación? El próximo mensaje entrante iniciará una nueva sesión. No se borrará el historial ni cerrarán tickets.'))return;
   botBusy=true;
   try{await api('pilot/workspace/bot-mode','PUT',{account,recipient,mode:next});botFeedback.textContent=next==='auto'?'Chatbot habilitado para el siguiente mensaje entrante.':next==='timed'?'Pausa de ocho horas registrada.':'Conversación finalizada.';await refresh()}catch(e){botFeedback.textContent=e.message}finally{botBusy=false;renderChat()}
  }
  activateBot.onclick=()=>changeBotMode('auto');pauseBot.onclick=()=>changeBotMode('timed');finishBot.onclick=()=>changeBotMode('closed');
  const settings=el('details');const settingsTitle=el('summary','⚙ Configuración de WhatsApp (administración)');settingsTitle.style.cssText='cursor:pointer;font-weight:600;padding:12px 0';settings.append(settingsTitle,connection,permissions,botSettings,alerts);
  settings.hidden=!adminView;settings.className='wa190-settings';settingsTitle.textContent='⚙ Configuración de WhatsApp · Cerrar ×';settings.append(manage,directoryPanel,deleteAllHistory);const gear=el('button','⚙');gear.type='button';gear.title='Configuración de WhatsApp';gear.setAttribute('aria-label',gear.title);gear.hidden=!adminView;gear.onclick=()=>{settings.open=!settings.open};header.append(gear);
  for(const n of [manage,directoryPanel,deleteAllHistory,deleteConversation])n.hidden=!adminView;
  for(const n of [newChat,newContact,quick,input,send])n.hidden=!sendView;
  if(!adminView)header.append(el('span',sendView?'Envío autorizado':'Solo lectura'));
  const layout=el('div');layout.style.cssText='display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:16px;align-items:start';
  const scopedStyle=el('style');scopedStyle.textContent='#phygitalWhatsAppWorkspace .wa-layout{grid-template-columns:minmax(230px,1fr) minmax(0,2.2fr)!important}@media(max-width:1100px){#phygitalWhatsAppWorkspace .wa-layout{grid-template-columns:minmax(0,1fr)!important}}#phygitalWhatsAppWorkspace [hidden]{display:none!important}#phygitalWhatsAppWorkspace p{margin:4px 0}#phygitalWhatsAppWorkspace h2,#phygitalWhatsAppWorkspace h3{margin:4px 0 8px}';scopedStyle.textContent+=' #phygitalWhatsAppWorkspace .wa-summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px} #phygitalWhatsAppWorkspace .wa-kpi{display:flex;flex-direction:column;align-items:flex-start;gap:6px;text-align:left;padding:14px;background:var(--ps-panel,#0b1d31);border:1px solid var(--ps-line,#1c3b59);color:var(--ps-text,#eef6ff)} #phygitalWhatsAppWorkspace .wa-kpi strong{font-size:25px} #phygitalWhatsAppWorkspace .wa-kpi span{font-size:12px} #phygitalWhatsAppWorkspace .wa-contact{display:flex;flex-direction:column;align-items:flex-start;text-align:left;gap:5px;width:100%;padding:12px;background:var(--ps-panel2,#122d49);color:var(--ps-text,#eef6ff);border:1px solid var(--ps-line,#1c3b59);white-space:normal} #phygitalWhatsAppWorkspace .wa-contact small{color:var(--ps-muted,#8eacc8);overflow-wrap:anywhere} #phygitalWhatsAppWorkspace .wa-contact.wa-selected{border-color:var(--ps-blue,#2196ff);box-shadow:inset 3px 0 var(--ps-blue,#2196ff)} #phygitalWhatsAppWorkspace .wa-state{font-weight:650;font-size:11px} #phygitalWhatsAppWorkspace .wa-case{margin-top:12px;border:1px solid var(--ps-line);border-radius:12px;padding:12px;background:var(--ps-panel)} #phygitalWhatsAppWorkspace .wa-case summary{cursor:pointer;font-weight:650;margin-bottom:8px} #phygitalWhatsAppWorkspace .wa-case button,#phygitalWhatsAppWorkspace .wa-case select{margin:4px} #phygitalWhatsAppWorkspace .wa-note{padding:8px;border-bottom:1px solid var(--ps-line);white-space:pre-wrap;overflow-wrap:anywhere} #phygitalWhatsAppWorkspace .wa-preview{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} @media(max-width:850px){#phygitalWhatsAppWorkspace .wa-summary{grid-template-columns:repeat(2,minmax(0,1fr))}}';layout.className='wa-layout';
  scopedStyle.textContent+=`
.ps-main:has(#phygitalWhatsAppWorkspace){padding:16px 18px 12px!important;min-width:0;box-sizing:border-box}
.ps-main:has(#phygitalWhatsAppWorkspace)>:not(#content):not(#globalMsg){display:none!important}
.ps-main:has(#phygitalWhatsAppWorkspace) #content.card{padding:0!important;margin:0!important;background:transparent!important;border:0!important;box-shadow:none!important;min-height:0!important}
#phygitalWhatsAppWorkspace{--wa-bg:#071524;--wa-panel:#0d2439;--wa-panel2:#102d48;--wa-line:#24425e;--wa-text:#edf6ff;--wa-muted:#91adc7;position:relative;box-sizing:border-box;height:calc(100dvh - 34px);min-height:480px;gap:11px!important;font-size:13px;line-height:1.45;color:var(--wa-text)!important}
#phygitalWhatsAppWorkspace *{box-sizing:border-box}
#phygitalWhatsAppWorkspace button,#phygitalWhatsAppWorkspace select,#phygitalWhatsAppWorkspace input,#phygitalWhatsAppWorkspace textarea{font:inherit;min-width:0}
#phygitalWhatsAppWorkspace button{width:auto!important;margin:0!important;box-shadow:none!important;text-transform:none!important}
#phygitalWhatsAppWorkspace [hidden]{display:none!important}
#phygitalWhatsAppWorkspace .wa190-header{flex:none;padding:0!important;gap:12px!important;justify-content:flex-start!important}
#phygitalWhatsAppWorkspace .wa190-header h2{font-size:22px!important;line-height:1.2;margin:0 auto 0 0!important;letter-spacing:-.3px}
#phygitalWhatsAppWorkspace .wa190-subtitle{display:block;font-size:12px;font-weight:400;color:var(--wa-muted);margin-top:6px}
#phygitalWhatsAppWorkspace .wa190-header .badge{border-radius:7px!important;padding:6px 9px!important;font-weight:650;white-space:nowrap}
#phygitalWhatsAppWorkspace .wa190-header button{padding:7px 12px!important}
#phygitalWhatsAppWorkspace .wa-summary{flex:none;display:grid;grid-template-columns:repeat(4,minmax(0,1fr))!important;gap:9px}
#phygitalWhatsAppWorkspace .wa-kpi{display:flex!important;flex-direction:row!important;align-items:center!important;gap:9px!important;padding:10px 12px!important;min-height:48px;background:var(--wa-panel)!important;border:1px solid var(--wa-line)!important;border-radius:10px!important;text-align:left}
#phygitalWhatsAppWorkspace .wa-kpi.active{border-color:#2196ff!important;background:#153957!important}
#phygitalWhatsAppWorkspace .wa-kpi strong{font-size:23px;line-height:1}
#phygitalWhatsAppWorkspace .wa-kpi small{font-size:11px;color:var(--wa-muted)}
#phygitalWhatsAppWorkspace .wa-layout{position:relative;display:grid!important;flex:1;min-height:0;grid-template-columns:minmax(230px,28%) minmax(0,1fr) minmax(205px,24%)!important;align-items:stretch!important;gap:0!important;border:1px solid var(--wa-line);border-radius:14px;overflow:hidden;background:var(--wa-panel)}
#phygitalWhatsAppWorkspace .wa-layout.wa190-no-details{grid-template-columns:minmax(230px,30%) minmax(0,1fr)!important}
#phygitalWhatsAppWorkspace .wa190-no-details .wa190-details{display:none!important}
#phygitalWhatsAppWorkspace .wa190-list,#phygitalWhatsAppWorkspace .wa190-chat{min-width:0;min-height:0;height:100%;display:flex!important;flex-direction:column;gap:0!important;margin:0!important;padding:0!important;background:var(--wa-panel)!important;border:0!important;border-radius:0!important;box-shadow:none!important}
#phygitalWhatsAppWorkspace .wa190-list{border-right:1px solid var(--wa-line)!important}
#phygitalWhatsAppWorkspace .wa190-list-head{flex:none;padding:13px;display:grid;gap:10px;border-bottom:1px solid var(--wa-line)}
#phygitalWhatsAppWorkspace .wa190-list-title{display:flex;align-items:center;justify-content:space-between;gap:8px}
#phygitalWhatsAppWorkspace h3{font-size:15px!important;margin:0!important}
#phygitalWhatsAppWorkspace .wa190-primary,#phygitalWhatsAppWorkspace .wa190-compose-row button{background:#1763d4!important;border:1px solid #2b89ed!important;color:white!important;font-weight:650;padding:9px 11px!important;white-space:nowrap}
#phygitalWhatsAppWorkspace .wa190-filters{display:flex;gap:5px;overflow:auto;scrollbar-width:thin;padding-bottom:2px}
#phygitalWhatsAppWorkspace .wa190-filters button{font-size:11px!important;padding:5px 7px!important;white-space:nowrap;background:transparent!important}
#phygitalWhatsAppWorkspace .wa190-filters button.active{border-color:#2196ff!important;background:var(--wa-panel2)!important}
#phygitalWhatsAppWorkspace .wa190-contacts{flex:1;min-height:0;max-height:none!important;overflow:auto!important;display:block!important;padding:6px;scrollbar-width:thin}
#phygitalWhatsAppWorkspace .wa-contact{display:grid!important;grid-template-columns:38px minmax(0,1fr);align-items:start!important;gap:9px!important;width:100%!important;text-align:left;border:1px solid transparent!important;border-radius:10px!important;background:transparent!important;padding:11px 8px!important;margin-bottom:3px!important}
#phygitalWhatsAppWorkspace .wa-contact.wa-selected{border-color:#2a5983!important;background:var(--wa-panel2)!important;box-shadow:inset 3px 0 #2196ff!important}
#phygitalWhatsAppWorkspace .wa190-avatar{width:38px;height:38px;display:grid;place-items:center;border-radius:50%;font-size:12px;font-weight:750;background:#19466e;color:#bfe2ff;flex-shrink:0}
#phygitalWhatsAppWorkspace .wa190-contact-body{min-width:0;display:grid;gap:3px}
#phygitalWhatsAppWorkspace .wa190-contact-top{display:flex;align-items:center;justify-content:space-between;gap:5px;min-width:0}
#phygitalWhatsAppWorkspace .wa190-contact-top strong,#phygitalWhatsAppWorkspace .wa190-contact-body small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
#phygitalWhatsAppWorkspace .wa190-contact-top small{flex:none;font-size:10px}
#phygitalWhatsAppWorkspace .wa190-contact-body small{color:var(--wa-muted);font-size:11px}
#phygitalWhatsAppWorkspace .wa-state{font-size:11px;margin-top:2px}
#phygitalWhatsAppWorkspace .wa190-center{position:relative;min-width:0;min-height:0;height:100%;overflow:hidden}
#phygitalWhatsAppWorkspace .wa190-center>section:not(.wa190-chat){position:absolute;inset:8px;z-index:12;overflow:auto;background:var(--wa-panel)!important;box-shadow:0 12px 36px #0008;margin:0!important}
#phygitalWhatsAppWorkspace .wa190-chat-head{flex:none;display:flex;align-items:center;gap:10px;padding:12px 14px;border-bottom:1px solid var(--wa-line);position:relative}
#phygitalWhatsAppWorkspace .wa190-chat-head .wa190-avatar{width:44px;height:44px;font-size:14px}
#phygitalWhatsAppWorkspace .wa190-ident{flex:1;min-width:0}
#phygitalWhatsAppWorkspace .wa190-ident h3,#phygitalWhatsAppWorkspace .wa190-ident p{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#phygitalWhatsAppWorkspace .wa190-ident p{font-size:11px;color:var(--wa-muted)}
#phygitalWhatsAppWorkspace .wa190-menu>summary{cursor:pointer;list-style:none;border:1px solid var(--wa-line);border-radius:9px;padding:6px 12px;font-size:18px}
#phygitalWhatsAppWorkspace .wa190-menu[open]{position:relative}
#phygitalWhatsAppWorkspace .wa190-menu[open]>div,#phygitalWhatsAppWorkspace .wa190-menu[open]>details{position:absolute;right:0;top:40px;min-width:205px;z-index:9;background:var(--wa-panel);border:1px solid var(--wa-line);padding:9px;border-radius:9px;box-shadow:0 8px 25px #0006}
#phygitalWhatsAppWorkspace .wa190-menu[open]>div{display:grid!important;gap:8px}#phygitalWhatsAppWorkspace .wa190-menu-body>div:not([hidden]){display:grid!important;gap:5px}#phygitalWhatsAppWorkspace .wa190-menu-body>details{padding:6px}#phygitalWhatsAppWorkspace .wa190-no-selection{grid-template-columns:minmax(190px,28%) minmax(0,1fr)!important}
#phygitalWhatsAppWorkspace .wa190-menu[open]>details{top:174px}
#phygitalWhatsAppWorkspace .wa190-menu[open]>details[open]{min-width:240px}
#phygitalWhatsAppWorkspace .wa190-statusbar{flex:none;display:flex;justify-content:space-between;align-items:center;gap:8px;padding:8px 12px;background:#f2b9400b;border-bottom:1px solid var(--wa-line);font-size:12px}
#phygitalWhatsAppWorkspace .wa190-statusbar button{font-size:11px!important;padding:7px 9px!important}
#phygitalWhatsAppWorkspace .wa190-transcript{position:relative;flex:1;min-height:0!important;height:auto!important;overflow:auto!important;border:0!important;border-radius:0!important;background:radial-gradient(circle at 20% 20%,#15374c32,transparent 35%),var(--wa-bg)!important;padding:18px 16px!important;scrollbar-width:thin;scrollbar-color:var(--wa-line) transparent;overflow-anchor:none}
#phygitalWhatsAppWorkspace .wa190-message{flex:none;max-width:88%!important;background:#132e49!important;border-radius:3px 12px 12px 12px!important;font-size:13px;line-height:1.5}
#phygitalWhatsAppWorkspace .wa190-message.out{background:#104b3c!important;border-radius:12px 3px 12px 12px!important}
#phygitalWhatsAppWorkspace .wa190-message-meta{display:block;text-align:right;color:#adc7d2;font-size:10px;margin-top:5px}
#phygitalWhatsAppWorkspace .wa190-delete-message{display:none!important}
#phygitalWhatsAppWorkspace .wa190-message:hover .wa190-delete-message:not([hidden]),#phygitalWhatsAppWorkspace .wa190-message:focus-within .wa190-delete-message:not([hidden]){display:inline-block!important}
#phygitalWhatsAppWorkspace .wa190-jump{align-self:center;flex:none;font-size:11px!important;padding:5px 9px!important}
#phygitalWhatsAppWorkspace .wa190-composer{flex:none;border-top:1px solid var(--wa-line);padding:10px 12px;display:grid;gap:7px;background:var(--wa-panel)}
#phygitalWhatsAppWorkspace .wa190-compose-row{display:flex;align-items:stretch;gap:8px}
#phygitalWhatsAppWorkspace .wa190-compose-row textarea{flex:1;min-height:42px!important;height:52px;max-height:115px;resize:vertical}
#phygitalWhatsAppWorkspace .wa190-compose-row button{align-self:stretch}
#phygitalWhatsAppWorkspace .wa190-compose-meta{font-size:10px;color:var(--wa-muted)}
#phygitalWhatsAppWorkspace .wa190-details{min-width:0;min-height:0;overflow:auto!important;padding:14px!important;margin:0!important;border:0!important;border-left:1px solid var(--wa-line)!important;border-radius:0!important;background:var(--wa-panel)!important;scrollbar-width:thin;display:flex;flex-direction:column;gap:12px}
#phygitalWhatsAppWorkspace .wa190-detail-head{display:flex;align-items:center;justify-content:space-between;gap:8px}
#phygitalWhatsAppWorkspace .wa190-profile{display:grid;justify-items:center;text-align:center;gap:5px;padding:10px 0 14px}
#phygitalWhatsAppWorkspace .wa190-profile .wa190-avatar{height:56px;width:56px;font-size:20px}
#phygitalWhatsAppWorkspace .wa190-field{display:grid;gap:3px;margin-bottom:11px;overflow-wrap:anywhere}
#phygitalWhatsAppWorkspace .wa190-field small,#phygitalWhatsAppWorkspace .wa190-details label{font-size:10px;color:var(--wa-muted);text-transform:uppercase;letter-spacing:.5px}
#phygitalWhatsAppWorkspace .wa190-field strong{font-size:12px;font-weight:650}
#phygitalWhatsAppWorkspace .wa190-details select,#phygitalWhatsAppWorkspace .wa190-details textarea{width:100%!important;margin:4px 0!important}
#phygitalWhatsAppWorkspace .wa190-details details{border-top:1px solid var(--wa-line);padding-top:10px}
#phygitalWhatsAppWorkspace .wa190-settings{display:none!important}
#phygitalWhatsAppWorkspace .wa190-settings[open]:not([hidden]){display:block!important;position:absolute;right:0;top:48px;bottom:18px;width:min(620px,100%);z-index:30;background:var(--wa-panel);border:1px solid var(--wa-line);border-radius:14px;box-shadow:0 15px 50px #0009;overflow:auto;padding:17px}
#phygitalWhatsAppWorkspace .wa190-settings button{margin:4px!important}
#phygitalWhatsAppWorkspace .wa190-foot{flex:none;display:flex;justify-content:space-between;font-size:10px;color:var(--wa-muted);gap:8px}
@media(max-width:1200px){#phygitalWhatsAppWorkspace .wa-layout{grid-template-columns:minmax(190px,27%) minmax(0,1fr) minmax(175px,23%)!important}#phygitalWhatsAppWorkspace .wa190-details{padding:10px!important}#phygitalWhatsAppWorkspace .wa190-list-head{padding:9px}#phygitalWhatsAppWorkspace .wa190-list-title{flex-wrap:wrap}#phygitalWhatsAppWorkspace .wa190-statusbar{flex-wrap:wrap}}
@media(max-width:1000px){#phygitalWhatsAppWorkspace .wa-layout,#phygitalWhatsAppWorkspace .wa-layout.wa190-no-details{grid-template-columns:minmax(155px,29%) minmax(0,1fr)!important}#phygitalWhatsAppWorkspace .wa190-details{position:absolute;right:0;top:0;bottom:0;width:min(260px,70%);z-index:15;box-shadow:0 8px 30px #0008}#phygitalWhatsAppWorkspace .wa-kpi{padding:7px!important;gap:4px!important}#phygitalWhatsAppWorkspace .wa-kpi small{font-size:10px}#phygitalWhatsAppWorkspace .wa-kpi strong{font-size:18px}}
@media(max-width:820px){#phygitalWhatsAppWorkspace{height:calc(100dvh - 24px);min-height:460px}#phygitalWhatsAppWorkspace .wa190-header h2{font-size:18px!important}#phygitalWhatsAppWorkspace .wa190-header .wa190-subtitle{display:none}#phygitalWhatsAppWorkspace .wa-contact{grid-template-columns:1fr}#phygitalWhatsAppWorkspace .wa-contact>.wa190-avatar{display:none}#phygitalWhatsAppWorkspace .wa190-chat-head{padding:8px}#phygitalWhatsAppWorkspace .wa190-chat-head .wa190-avatar{display:none}#phygitalWhatsAppWorkspace .wa190-transcript{padding:9px!important}#phygitalWhatsAppWorkspace .wa190-message{max-width:96%!important}#phygitalWhatsAppWorkspace .wa190-list-title h3{font-size:12px!important}}
@media(max-width:540px){#phygitalWhatsAppWorkspace .wa-summary{grid-template-columns:repeat(2,minmax(0,1fr))!important}#phygitalWhatsAppWorkspace .wa-layout,#phygitalWhatsAppWorkspace .wa-layout.wa190-no-details{grid-template-columns:115px minmax(0,1fr)!important}#phygitalWhatsAppWorkspace .wa190-list-head{padding:6px}#phygitalWhatsAppWorkspace .wa190-list-title h3{display:none}#phygitalWhatsAppWorkspace .wa190-contact-top small{display:none}#phygitalWhatsAppWorkspace .wa190-composer{padding:6px}#phygitalWhatsAppWorkspace .wa190-compose-row button{padding:7px!important}}
`;
  scopedStyle.textContent+=`
/* UI191: full-width status filters, no cropped pills or horizontal scrollbar. */
#phygitalWhatsAppWorkspace .wa190-filters{flex:none;flex-wrap:wrap;overflow:visible!important;padding:0!important;gap:7px!important;align-items:center}
#phygitalWhatsAppWorkspace .wa190-filters button{flex:0 0 auto!important;min-width:max-content!important;width:auto!important;max-width:none!important;padding:6px 11px!important;line-height:1.35;white-space:nowrap!important;font-size:12px!important;border-radius:20px!important}
#phygitalWhatsAppWorkspace .wa190-filters button.active{background:#0c64c9!important;color:#fff!important}
#phygitalWhatsAppWorkspace .wa190-list-head .wa190-filters{display:none!important}
#phygitalWhatsAppWorkspace>.wa190-filters{padding:10px 12px!important;border:1px solid var(--wa-line);border-radius:12px;background:var(--wa-panel)}
#phygitalWhatsAppWorkspace .wa190-chat-head .wa190-ident h3{font-size:17px!important}
#phygitalWhatsAppWorkspace .wa190-transcript{background-color:#071b2d!important;background-image:radial-gradient(circle at 15% 20%,#19364d45 0,transparent 30%),radial-gradient(circle at 80% 70%,#143e533b 0,transparent 36%)!important}
#phygitalWhatsAppWorkspace .wa190-compose-row button{background:#0b8260!important;border-color:#20ad86!important;border-radius:22px!important}
#phygitalWhatsAppWorkspace .wa190-details .wa190-field{border-bottom:1px solid #24425e55;padding-bottom:8px}
#phygitalWhatsAppWorkspace .wa190-details .wa190-profile{padding:6px 0 10px}
#phygitalWhatsAppWorkspace .wa190-detail-head{position:sticky;top:0;background:var(--wa-panel);z-index:2;padding-bottom:8px}
#phygitalWhatsAppWorkspace .wa190-contacts{scrollbar-color:#24425e transparent}
@media(max-width:820px){#phygitalWhatsAppWorkspace>.wa190-filters{gap:4px!important;padding:6px!important}#phygitalWhatsAppWorkspace .wa190-filters button{padding:4px 7px!important;font-size:10px!important}}
`;
  const right=el('div');right.className='wa190-center';right.append(editor,form,chat);
  layout.append(list,right,casePanel);container.append(scopedStyle,header,summary,tabs,layout,settings);
  function setDetails(open){detailsOpen=open;layout.classList.toggle('wa190-no-details',!open);showDetails.setAttribute('aria-expanded',String(open));if(open)loadCase()}
  showDetails.onclick=()=>setDetails(!detailsOpen);caseClose.onclick=()=>setDetails(false);
  settings.open=false;header.classList.add('wa190-header');showDetails.setAttribute('aria-expanded','true');
  const subtitle=el('small','WhatsApp Business · Centro de soporte');subtitle.className='wa190-subtitle';heading.append(subtitle);
  const foot=el('div','● Historial persistente · Actualización sin salir de la conversación');foot.className='wa190-foot';foot.append(el('span','UI 2026.12.10-201'));container.append(foot);
  if(matchMedia('(max-width:1000px)').matches)setDetails(false);
  input.placeholder='Escribe un mensaje…';input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();if(!send.disabled)send.click()}});
  notesToggle.open=true;
  send.onclick=async()=>{if(sending||!canSend()||!input.value.trim())return;const target=activeRecipient,text=input.value,accountAtSend=viewAccount;sending=true;send.disabled=true;newChat.disabled=true;updateList();try{await api('pilot/send','POST',{text,recipient:target,account:accountAtSend});if(activeRecipient===target&&input.value===text){input.value='';drafts.delete(draftKey(target))}await refresh()}catch(e){botFeedback.textContent=e.message}finally{sending=false;send.disabled=!canSend();newChat.disabled=!sendView||!connected;updateList()}};
  let photoObserver=null,photoUrls=new Set(),photoAbort=new AbortController();
  releasePhotos=()=>{
   photoAbort.abort();photoAbort=new AbortController();photoObserver?.disconnect();photoObserver=null;
   for(const url of photoUrls)URL.revokeObjectURL(url);photoUrls.clear();
  };
  function showPhoto(m,recipient,account){
   const wrapper=el('div');wrapper.style.cssText='max-width:100%;margin:7px 0';
   const loading=el('p','📷 Cargando fotografía…');wrapper.append(loading);
   let started=false;
   async function load(){
    if(started||!wrapper.isConnected)return;started=true;
    const token=localStorage.getItem('phygital_token')||'',signal=photoAbort.signal;
    try{
     const url='/api/whatsapp-web/pilot/workspace/photo/'+encodeURIComponent(m.cursor)+'?account='+encodeURIComponent(account)+'&recipient='+encodeURIComponent(recipient);
     const response=await fetch(url,{headers:{Authorization:'Bearer '+token},cache:'no-store',signal});
     if(!response.ok)throw Error('Fotografía no disponible');
     const blob=await response.blob();
     if(signal.aborted||!wrapper.isConnected||panel!==container||activeRecipient!==recipient||viewAccount!==account||token!==localStorage.getItem('phygital_token'))return;
     if(blob.type!=='image/jpeg')throw Error('Formato no válido');
     const objectUrl=URL.createObjectURL(blob);photoUrls.add(objectUrl);
     const img=el('img');img.src=objectUrl;img.alt='Fotografía enviada por el cliente';img.style.cssText='display:block;width:auto;max-width:100%;max-height:320px;object-fit:contain;border-radius:9px';
     const download=el('a','⬇ Descargar fotografía');download.href=objectUrl;download.download='foto-'+m.cursor+'.jpg';download.style.cssText='display:inline-block;margin-top:7px;color:#a9d5fa;font-size:12px';
     const enlarge=el('button','Ver imagen completa');enlarge.type='button';enlarge.style.cssText='font-size:12px;padding:5px 8px;margin:6px 0;width:auto';
     enlarge.onclick=()=>{img.style.maxHeight=img.style.maxHeight==='none'?'320px':'none';enlarge.textContent=img.style.maxHeight==='none'?'Reducir imagen':'Ver imagen completa'};
     wrapper.replaceChildren(img,enlarge,download);
    }catch(e){if(!signal.aborted&&wrapper.isConnected){loading.textContent='📷 No se pudo cargar la fotografía.';const retry=el('button','Reintentar');retry.type='button';retry.onclick=()=>{started=false;retry.remove();loading.textContent='Cargando fotografía…';load()};wrapper.append(retry)}}
   }
   // Request bytes only for photographs near the visible transcript.
   if(typeof IntersectionObserver==='function'){
    if(!photoObserver)photoObserver=new IntersectionObserver(entries=>{for(const entry of entries)if(entry.isIntersecting){photoObserver?.unobserve(entry.target);entry.target._loadPhoto?.()}},{root:transcript,rootMargin:'200px'});
    wrapper._loadPhoto=load;photoObserver.observe(wrapper);
   }else setTimeout(load,0);
   return wrapper;
  }
  let lastTranscript='';
  host.replaceChildren(container);
  document.querySelectorAll('.ps-side .nav button').forEach(b=>b.classList.remove('ps-active'));
  button?.classList.add('ps-active');button?.setAttribute('aria-current','page');
  observer=new MutationObserver(()=>{if(panel===container&&!host.contains(container))close()});observer.observe(host,{childList:true});
  function resetHistory(){historyGeneration++;historyRows=[];historyFor='';historyRevision='';nextBefore=null;lastTranscript='';older.hidden=true;releasePhotos();transcript.replaceChildren();newMessages.hidden=true}
  async function removeHistory(recipient='',cursor=null){
   if(!adminView||deletingHistory||sending||!viewAccount)return;
   const account=viewAccount;
   const scope=cursor?'este mensaje':recipient?'todo el historial del contacto seleccionado':'TODOS los historiales de la cuenta +'+account;
   const confirmation=window.prompt('Eliminar definitivamente '+scope+' en Phygital. No se borrará de WhatsApp. Escribe ELIMINAR.');
   if(confirmation!=='ELIMINAR')return;
   deletingHistory=true;deleteConversation.disabled=true;deleteAllHistory.disabled=true;
   try{
    const d=await api('pilot/history/delete','POST',{account,recipient,cursor,confirmation});
    if(panel!==container)return;
    resetHistory();renderChat();deletionStatus.textContent='Mensajes eliminados: '+d.deleted;
    await refresh();
   }catch(e){deletionStatus.textContent=e.message}
   finally{deletingHistory=false;deleteConversation.disabled=!activeRecipient;deleteAllHistory.disabled=!viewAccount}
  }
  deleteConversation.className='danger';deleteConversation.onclick=()=>removeHistory(activeRecipient);
  deleteAllHistory.onclick=()=>removeHistory();
  function showHistoryError(e){if(panel===container)status.textContent='Historial: '+e.message}
  async function loadHistory(before=0){
   if(historyLoading||!activeRecipient||panel!==container)return;
   const target=activeRecipient,accountAtRequest=viewAccount,generation=historyGeneration;historyLoading=true;older.disabled=true;
   try{
    const d=await api('pilot/history?recipient='+encodeURIComponent(target)+'&before='+before);
    if(panel!==container||target!==activeRecipient||accountAtRequest!==viewAccount||d.account!==viewAccount||generation!==historyGeneration)return;
    if(historyFor===target&&historyRevision!==(d.revision||'')){resetHistory();renderChat();if(before)return}
    historyRevision=d.revision||'';
    const rows=d.messages||[];
    if(historyFor!==target){historyRows=[];historyFor=target}
    const byCursor=new Map(historyRows.map(m=>[m.cursor,m]));
    for(const m of rows)byCursor.set(m.cursor,m);
    historyRows=[...byCursor.values()].sort((a,b)=>a.cursor-b.cursor);
    if(before||nextBefore===null&&historyRows.length<=100)nextBefore=d.next_before;
    older.hidden=!nextBefore;
    renderChat();
   }finally{historyLoading=false;older.disabled=false;if(panel===container&&generation!==historyGeneration&&activeRecipient)queueMicrotask(()=>loadHistory().catch(showHistoryError))}
  }
  older.onclick=()=>{if(nextBefore)loadHistory(nextBefore).catch(showHistoryError)};
  function renderChat(){
    const selected=contacts.find(c=>c.phone===activeRecipient);
    const botMode=selected?.bot_mode||'new';
    const origin=selected?.origin==='outbound'?'Iniciada por Phygital':selected?.origin==='inbound'?'Iniciada por cliente':'Sin origen registrado';
    botState.textContent=!selected?'Selecciona una conversación':origin+' · '+(!botEnabled?'Chatbot general desactivado':botMode==='timed'?'Chatbot en pausa hasta '+new Date(selected.pause_until*1000).toLocaleString():botMode==='closed'?'Conversación finalizada':botMode==='human'?(selected.owner_name?'En atención: '+selected.owner_name+' · Chatbot bloqueado':'En espera de asesor · Chatbot bloqueado'):botMode==='auto'?'Chatbot habilitado (sujeto a empresa y atención humana)':'Chatbot según el próximo mensaje');
    botState.style.fontWeight='650';botState.style.color=stateColors[botMode]||stateColors.new;
    const ownedElsewhere=Boolean(selected?.owner_id&&!selected.owned_by_me);
    activateBot.disabled=botBusy||!selected||!botEnabled||botMode==='auto'||ownedElsewhere;
    pauseBot.disabled=botBusy||!selected||botMode==='human'||ownedElsewhere;
    finishBot.disabled=botBusy||!selected||botMode==='closed'||ownedElsewhere;
    contactLabel.textContent=selected?[selected.company_name||selected.company,selected.store_name||selected.store,'+'+selected.phone].filter(Boolean).join(' · '):'Selecciona un contacto autorizado';
    chatTitle.textContent=nameOf(selected);chatAvatar.textContent=selected?initials(selected):'–';showDetails.disabled=!selected;layout.classList.toggle('wa190-no-selection',!selected);renderCase();
    send.disabled=!canSend()||sending;input.disabled=!canSend();quick.disabled=!canSend();
    mode.textContent=ownedElsewhere?'Atención a cargo de '+selected.owner_name:!sendView?'Solo lectura':selected?.bot_mode==='human'&&!selected.owner_id?'Toma la conversación antes de responder':canSend()?'Puedes responder · Historial guardado':'Sin permiso de envío o WhatsApp desconectado';
    deleteConversation.disabled=deletingHistory||sending||!activeRecipient;deleteAllHistory.disabled=deletingHistory||sending||!viewAccount;
    const messages=historyFor===activeRecipient?historyRows:[];
    const fingerprint=JSON.stringify([activeRecipient,messages]);
    if(fingerprint!==lastTranscript){
     const previousTop=transcript.scrollTop,previousHeight=transcript.scrollHeight,nearBottom=previousHeight-previousTop-transcript.clientHeight<90;const firstView=!lastTranscript||!transcript.querySelector('[data-cursor]');const anchor=[...transcript.children].find(n=>n.dataset?.cursor&&n.offsetTop+n.offsetHeight>=previousTop);const anchorId=anchor?.dataset.cursor,anchorOffset=anchor?anchor.offsetTop-previousTop:0;
     const existing=new Map([...transcript.children].filter(n=>n.dataset?.cursor).map(n=>[n.dataset.cursor,n]));
     const labels={received:'Recibido',queued:'En cola',dispatching:'Enviando',accepted_by_client:'Aceptado por WhatsApp; entrega no confirmada',unconfirmed:'Sin confirmar'};
     const rows=messages.map(m=>{
      const key=String(m.cursor),old=existing.get(key),outgoing=m.direction==='outbound';const messageKey=JSON.stringify([m.text,m.photo,m.direction]);if(old&&old.dataset.messageKey===messageKey){old.querySelector('.wa190-message-meta').textContent=(labels[m.status]||m.status)+' · '+new Date(m.at*1000).toLocaleString();const remove=old.querySelector('.wa190-delete-message');if(remove)remove.disabled=['queued','dispatching'].includes(m.status);return old}
      const bubble=el('div');bubble.dataset.cursor=key;bubble.dataset.messageKey=messageKey;bubble.className='wa190-message'+(outgoing?' out':'');
      bubble.style.cssText='align-self:'+(outgoing?'flex-end':'flex-start')+';max-width:85%;background:'+(outgoing?'#0d4939':'#122d49')+';color:#eef6ff'+';border-radius:12px;padding:10px 12px;overflow-wrap:anywhere;white-space:pre-wrap';
      const meta=el('small',(labels[m.status]||m.status)+' · '+new Date(m.at*1000).toLocaleString());meta.className='wa190-message-meta';
      const remove=el('button','Eliminar mensaje');remove.hidden=!adminView;remove.className='danger wa190-delete-message';bubble.tabIndex=0;remove.style.cssText='width:auto;font-size:11px;padding:4px 8px;margin-top:6px';remove.disabled=['queued','dispatching'].includes(m.status);const number=activeRecipient;remove.onclick=()=>removeHistory(number,m.cursor);bubble.append(el('div',m.text));if(m.photo)bubble.append(showPhoto(m,activeRecipient,viewAccount));bubble.append(meta,remove);return bubble;
     });
     const nextSet=new Set(rows);for(const n of [...transcript.children])if(!nextSet.has(n)){for(const img of n.querySelectorAll('img')){if(photoUrls.has(img.src)){URL.revokeObjectURL(img.src);photoUrls.delete(img.src)}}n.remove()}
     if(rows.length){rows.forEach((row,i)=>{if(transcript.children[i]!==row)transcript.insertBefore(row,transcript.children[i]||null)})}else transcript.append(el('p','Todavía no hay mensajes.'));
     lastTranscript=fingerprint;
     if(firstView||nearBottom){transcript.scrollTop=transcript.scrollHeight;newMessages.hidden=true}else{const saved=[...transcript.children].find(n=>n.dataset.cursor===anchorId);transcript.scrollTop=saved?saved.offsetTop-anchorOffset:previousTop;newMessages.hidden=false}
    }
  }
  let refreshing=false;
  async function refresh(){
   if(refreshing||panel!==container)return;
   refreshing=true;
   try{const d=await api('pilot/status');if(panel!==container)return;if(d.access_mode!==accessMode){close();return}
    status.textContent='Estado: '+({disabled:'Deshabilitado por seguridad',offline:'Desconectado',initializing:'Iniciando',qr:'Escanea el QR',approval_pending:'Esperando autorización del administrador',ready:'Conectado',error:'Error de conexión'}[d.connection]||d.connection)+(d.runtime_available?'':' | Runtime pendiente')+(d.recipient?' | Alertas: '+d.recipient:'')+' | Puente Android sin cambios'+(d.diagnostic?' | Diagnóstico: '+({initialization_timeout:'Tiempo de inicio agotado. Reintenta la vinculación.',initialization_failed:'No se pudo iniciar el navegador interno.'}[d.diagnostic]||d.diagnostic):'')+(d.exit_code!=null?' ('+d.exit_code+')':'');
    const nextAccount=d.account||'';if(viewAccount!==nextAccount){drafts.clear();noteDrafts.clear();viewAccount=nextAccount;activeRecipient='';input.value='';caseData=null;noteInput.value='';caseFeedback.textContent='';resetHistory()}
    const nextApproval=d.approval_id||'';if(approvalId!==nextApproval){approvalId=nextApproval;confirmNumber.value='';approvalFeedback.textContent=''}
    candidate=d.pending_account||'';approval.hidden=!approvalId||!candidate;detected.textContent='Cuenta detectada: +'+candidate;confirmLink.disabled=approving||!approvalId;if(!approval.hidden&&nextApproval!==settings.dataset.approval){settings.dataset.approval=nextApproval;settings.open=true}
    start.disabled=!d.enabled||!d.runtime_available||d.server_worker;start.textContent=d.connection==='error'&&!d.server_worker?'Reintentar vinculación':'Vincular WhatsApp';stop.disabled=!d.enabled;connected=Boolean(d.connected);contacts=d.contacts||[];currentMessages=d.messages||[];botEnabled=Boolean(d.automatic_replies);
    if(!contacts.some(c=>c.phone===activeRecipient)){rememberDraft();activeRecipient=contacts[0]?.phone||'';caseData=null;restoreDraft();caseFeedback.textContent='';resetHistory()}
    send.disabled=!canSend()||sending;newChat.disabled=!connected||sending;compose.disabled=!connected||sending;
    if(alerts.open&&Date.now()-alertAt>=15000)await loadAlerts();
    connectionChip.textContent=connected?'● Conectado':({qr:'Escanea el QR',approval_pending:'Autorización pendiente',initializing:'Iniciando',error:'Error de conexión',disabled:'Deshabilitado'}[d.connection]||'Desconectado');connectionChip.style.color=connected?'#79f0b3':'#f2b940';
    updateList();renderChat();if(activeRecipient){await loadHistory();if(detailsOpen)await loadCase()}
    qr.style.cssText='width:240px;max-width:100%;align-self:center;background:white;padding:8px';qr.hidden=!d.qr;if(d.qr)qr.src=d.qr;else qr.removeAttribute('src');
   }catch(e){connected=false;connectionChip.textContent='Error de conexión';status.textContent=e.message;send.disabled=true;newChat.disabled=true;compose.disabled=true;qr.hidden=true;approval.hidden=true;approvalId=''}finally{refreshing=false}
  }
  container.addEventListener('wa190:select',event=>{const options=event.detail||{};if(typeof options.filter==='string'&&Array.from(filter.options).some(o=>o.value===options.filter))filter.value=options.filter;if(typeof options.recipient==='string'&&contacts.some(c=>c.phone===options.recipient))selectContact(options.recipient);updateList()});
  await refresh();
  if(panel===container){
   if(typeof options.filter==='string'&&Array.from(filter.options).some(o=>o.value===options.filter))filter.value=options.filter;
   if(typeof options.recipient==='string'&&contacts.some(c=>c.phone===options.recipient))selectContact(options.recipient);
   updateList();timer=setInterval(refresh,3000);
  }
 }
 async function verify(){
  if(busy)return;busy=true;
  try{const token=localStorage.getItem('phygital_token')||'';if(token!==identity){clear();accessMode='off';identity=token}if(!token)return;const access=await api('pilot/workspace/access');if(token!==localStorage.getItem('phygital_token'))return;const next=access.mode==='admin'?'admin':'off';if(next!==accessMode){const wasOpen=Boolean(panel?.isConnected);close();accessMode=next;if(next==='off'){clear();return}if(wasOpen&&button?.isConnected){await open();return}}if(next==='off'){clear();return}if(panel&&!panel.isConnected)close();if(button?.isConnected)return;
   const anchor=document.getElementById('navDiagnostics')||document.getElementById('logoutBtn');
   const sidebar=anchor?.closest('aside')||document.querySelector('aside');
   if(!sidebar)return;
   button=el('button','💬 Bandeja de atención');button.id='navWhatsAppPilot';button.type='button';button.onclick=open;
   if(anchor?.parentElement && sidebar.contains(anchor))anchor.before(button);else sidebar.append(button);
  }catch(e){if(e.status===401||e.status===403||identity!==localStorage.getItem('phygital_token'))clear()}finally{busy=false}
 }
 document.addEventListener('click',event=>{const nav=event.target.closest?.('.ps-side .nav button');if(panel&&nav&&nav!==button)close()},true);
 document.addEventListener('phygital:open-inbox',async event=>{
  if(accessMode==='off')await verify();
  if(accessMode==='admin')await open(event.detail||{});
 });
 setInterval(verify,5000);verify();
})();
"""
