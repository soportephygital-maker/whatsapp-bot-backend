'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),{JSDOM}=require('jsdom');
const dom=new JSDOM('<!doctype html><html><body><div id="content"></div></body></html>',{url:'https://phygital.example/dashboard',runScripts:'outside-only',pretendToBeVisual:true});
const w=dom.window,d=w.document;w.matchMedia=()=>({matches:false});w.localStorage.setItem('test-token','test-only');
const source=fs.readFileSync('../app/routers/dashboard_email_milestone_patch.py','utf8');
const start=source.indexOf('/* UI191: case chats use'),end=source.indexOf("\n'''\n    marker=",start);
assert(start>=0&&end>start);
const mock=`
const TK='test-token',$=id=>document.getElementById(id);
let LIVE_CHAT_ID=null,LIVE_VIEW='',calls=0;
const data=[{id:12,company_id:1,company_name:'IQOS',wa_user_id:'local:525550000001',status:'open'},{id:13,company_id:2,company_name:'Coppel',wa_user_id:'local:525550000002',status:'human_active'}];
let msgs=[{id:1,direction:'inbound',body:'Hola',created_at:'2026-12-10'}];
async function api(path){if(path==='/api/conversation-history/companies')return [{id:1,key:'IQOS',name:'IQOS',total:1,open:1,closed:0},{id:2,key:'COPPEL',name:'Coppel',total:1,open:1,closed:0}];if(path==='/api/conversaciones')return data;if(path.endsWith('/mensajes'))return msgs;throw Error(path)}
async function openChat(id){
 LIVE_VIEW='chat';LIVE_CHAT_ID=id;
 $('content').innerHTML='<button id="backChats">Regresar</button><h2>Chat</h2><div><b>Empresa</b></div><div class="ticket-status-card"><button id="follow">Seguimiento</button></div><div class="card chat" id="chatBox"><div class="bubble in">Hola</div></div><textarea id="replyText"></textarea><button id="sendReply">Enviar</button><div class="case-photo-gallery">Evidencia</div>';
 $('follow').onclick=()=>calls++;
 $('sendReply').onclick=async()=>{calls++;await openChat(id)};
}
async function liveChat(){}
function markDashboardNavActive(){}
async function conv(companyId=null){LIVE_VIEW='conv';LIVE_CHAT_ID=null;$('content').innerHTML=data.filter(x=>companyId==null||x.company_id===companyId).map(x=>'<div class="row" data-conv="'+x.id+'"><button class="open-chat">'+x.company_name+'</button></div>').join('')}

window.testData={get calls(){return calls},msgs,open:id=>openChat(id),refresh:()=>liveChat(),history:()=>conv()};
`;
(async()=>{try{
 w.eval(mock+source.slice(start,end));
 await w.testData.open(12);
 let root=d.getElementById('case191Workspace');
 assert(root&&root.querySelector('.case191-layout').children.length===3);
 assert(root.querySelector('.case191-tools #follow'));
 assert(root.querySelector('.case191-tools .case-photo-gallery'));
 assert(root.querySelector('.case191-composer #replyText'));
 root.querySelector('#follow').click();assert.equal(w.testData.calls,1);
 let input=root.querySelector('#replyText');input.value='Mi borrador';input.dispatchEvent(new w.Event('input'));
 await w.testData.open(13);await w.testData.open(12);
 root=d.getElementById('case191Workspace');assert.equal(root.querySelector('#replyText').value,'Mi borrador');
 await w.testData.refresh();const bubble=root.querySelector('#chatBox .bubble');
 w.testData.msgs.push({id:2,direction:'outbound',body:'Respuesta',created_at:'2026-12-10'});
 await w.testData.refresh();assert.equal(root.querySelector('#chatBox .bubble'),bubble);assert(root.querySelector('#chatBox').textContent.includes('Respuesta'));
 root.querySelector('.case191-right-head button').click();assert(root.querySelector('.case191-layout').classList.contains('case191-hide-right'));
 root.querySelector('#sendReply').click();await new Promise(r=>setTimeout(r,30));
 assert.equal(w.testData.calls,2);assert.equal(d.getElementById('replyText').value,'');
 await w.testData.history();assert.equal(d.querySelectorAll('.history192-card').length,3);
 d.querySelector('.history192-card').click();await new Promise(r=>setTimeout(r,30));assert(d.querySelector('.history192-company'));assert.equal(d.querySelectorAll('.history192-cases [data-conv]').length,1);
 console.log('Case chat: three panels, original actions, evidence, drafts and incremental refresh passed');
}finally{w.close()}})().catch(e=>{console.error(e);process.exitCode=1});
