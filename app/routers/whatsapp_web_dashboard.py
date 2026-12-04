"""Manual linked-device entry point; never proxies credentials or claims a connection."""
from fastapi import APIRouter, Depends
from fastapi.responses import Response
from .super_admin import require_super_admin

router = APIRouter()

@router.get("/api/whatsapp-web/status")
def status(_=Depends(require_super_admin)):
    return {"mode": "manual", "connection": "not_verified", "automated_transport": False, "android_bridge": "unchanged"}

@router.get("/whatsapp-web-dashboard.js")
def script():
    return Response(JS, media_type="application/javascript", headers={"Cache-Control": "no-store"})

JS = r"""
(() => {
  let button=null, panel=null, identityToken='', busy=false;
  function clear(){button?.remove();panel?.remove();button=null;panel=null;}
  async function verify(){
    if(busy)return;
    busy=true;
    try{
      const token=localStorage.getItem('phygital_token')||'';
      if(token!==identityToken){clear();identityToken=token;}
      if(!token)return;
      const r=await fetch('/api/whatsapp-web/status',{headers:{Authorization:'Bearer '+token},cache:'no-store'});
      if(!r.ok||token!==localStorage.getItem('phygital_token')){clear();return;}
      if(button)return;
      button=document.createElement('button');
      button.textContent='WhatsApp Web';
      button.style.cssText='position:fixed;bottom:72px;right:16px;z-index:8999;width:auto;padding:12px;';
      button.onclick=()=>{
        if(panel){panel.remove();panel=null;return;}
        panel=document.createElement('section');
        panel.style.cssText='position:fixed;inset:10% 8%;overflow:auto;background:white;color:#17202a;border:1px solid #999;border-radius:12px;padding:24px;z-index:9002;';
        const h=document.createElement('h2');h.textContent='WhatsApp Business — vinculación desde PC';
        const p=document.createElement('p');p.textContent='Abre WhatsApp Web en esta computadora. En el teléfono entra en Dispositivos vinculados y escanea el QR que aparece en el sitio oficial.';
        const a=document.createElement('a');a.href='https://web.whatsapp.com/';a.target='_blank';a.rel='noopener noreferrer';a.textContent='Abrir WhatsApp Web / escanear QR';
        const note=document.createElement('p');note.textContent='Vinculación manual. Phygital no puede verificar esta sesión ni enviar mensajes por ella todavía. El puente Android sigue funcionando con las empresas seleccionadas.';
        const close=document.createElement('button');close.textContent='Cerrar';close.onclick=()=>{panel.remove();panel=null;};
        panel.append(h,p,a,note,close);document.body.append(panel);
      };
      document.body.append(button);
    }catch(_){clear();}finally{busy=false;}
  }
  setInterval(verify,5000);verify();
})();
"""
