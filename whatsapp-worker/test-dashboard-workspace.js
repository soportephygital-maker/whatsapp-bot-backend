'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {JSDOM}=require('jsdom');
const dom=new JSDOM('<!doctype html><html><body><div class="ps-main"><div id="content" class="card"></div></div><aside class="ps-side"><div class="nav"><button id="logoutBtn">Salir</button></div></aside></body></html>',{url:'https://phygital.example/dashboard',runScripts:'outside-only',pretendToBeVisual:true});
const w=dom.window,d=w.document,intervals=[];
w.localStorage.setItem('phygital_token','test-only');
w.matchMedia=()=>({matches:false});
w.setInterval=(cb,ms)=>{intervals.push({cb,ms});return intervals.length};
w.clearInterval=()=>{};
w.confirm=()=>true;
const contacts=[{phone:'525550000001',name:'Ana',company:'IQOS',store:'Tienda A',bot_mode:'human',owner_id:null,can_send:true},{phone:'525550000002',name:'Luis',company:'Coppel',store:'Tienda B',bot_mode:'auto',can_send:true}];
const messages=[{cursor:1,recipient:contacts[0].phone,direction:'inbound',text:'Mensaje de Ana',at:100,status:'received'},{cursor:2,recipient:contacts[1].phone,direction:'inbound',text:'Mensaje de Luis',at:101,status:'received'}];
const account='525550000000';
const calls=[];
w.fetch=async(url,options={})=>{
 calls.push({url,method:options.method});
 let body;
 if(url.endsWith('/workspace/access'))body={mode:'admin'};
 else if(url.endsWith('/workspace/status'))body={access_mode:'admin',account,connected:true,enabled:true,runtime_available:true,server_worker:true,automatic_replies:true,connection:'ready',contacts,messages};
 else if(url.includes('/workspace/history?')){const number=new URL(url,'https://phygital.example').searchParams.get('recipient');body={account,revision:'1',messages:messages.filter(x=>x.recipient===number),next_before:null}}
 else if(url.includes('/workspace/case?'))body={notes:[],assignees:[]};
 else if(url.endsWith('/workspace/case')&&options.method==='PUT'){contacts[0].owner_id=1;contacts[0].owned_by_me=true;contacts[0].owner_name='admin';body={status:'ok'}}
 else throw Error('Unexpected mock route: '+url);
 return {ok:true,json:async()=>structuredClone(body)};
};
const tick=()=>new Promise(resolve=>setTimeout(resolve,15));
(async()=>{
 try{
  w.eval(fs.readFileSync(process.argv[2],'utf8'));
  await tick();
  d.getElementById('navWhatsAppPilot').click();
  await tick();await tick();
  const root=d.getElementById('phygitalWhatsAppWorkspace');
  assert(root,'workspace did not open');
  const layout=root.querySelector('.wa-layout');
  assert.equal(layout.children.length,3);
  const tabs=root.querySelector('.wa190-filters');assert.equal(tabs.parentElement,root);assert.equal(tabs.children.length,7);assert(tabs.textContent.includes('Todas · 2'));
  assert(root.querySelector('.wa190-details'));
  assert(root.querySelector('.wa190-composer'));
  assert(root.querySelector('.wa190-transcript').textContent.includes('Mensaje de Ana'));
  const take=[...root.querySelectorAll('button')].find(b=>b.textContent.includes('Tomar conversación'));
  assert(take&&!take.hidden);
  take.click();await tick();await tick();
  const input=root.querySelector('.wa190-composer textarea');
  assert(!input.disabled);
  input.value='Borrador de Ana';
  [...root.querySelectorAll('.wa-contact')].find(b=>b.textContent.includes('Luis')).click();await tick();await tick();
  assert.equal(input.value,'');
  input.value='Borrador de Luis';
  [...root.querySelectorAll('.wa-contact')].find(b=>b.textContent.includes('Ana')).click();await tick();await tick();
  assert.equal(input.value,'Borrador de Ana');
  const bubble=root.querySelector('.wa190-message');
  assert(bubble);
  const refresh=intervals.find(i=>i.ms===3000);
  assert(refresh);
  messages.push({cursor:3,recipient:contacts[0].phone,direction:'inbound',text:'Nuevo mensaje',at:102,status:'received'});
  await refresh.cb();await tick();
  assert.equal(input.value,'Borrador de Ana');
  assert.equal(root.querySelector('.wa190-message'),bubble,'existing messages must not be rebuilt');
  assert(root.querySelector('.wa190-transcript').textContent.includes('Nuevo mensaje'));
  root.querySelector('.wa190-detail-head button').click();
  assert(layout.classList.contains('wa190-no-details'));
  root.querySelector('[aria-label="Mostrar u ocultar datos del cliente"]').click();
  assert(!layout.classList.contains('wa190-no-details'));
  await tick();await tick();
  console.log('Workspace UI190: layout, claim, draft, live message reuse and details toggle passed');
 }finally{w.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
