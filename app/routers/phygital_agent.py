"""Read-only supervisor. No WhatsApp sends, customer content or autonomous writes."""
import os
import threading
import time
from datetime import datetime, timezone
import requests
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import text
from ..database import SessionLocal
from ..models import Company
from ..services.decision_tree import match_response_with_action
from .super_admin import require_super_admin

router = APIRouter(prefix="/api/agent", tags=["agent"], dependencies=[Depends(require_super_admin)])
_lock = threading.Lock()
_history = []
_started = False

def routing_config():
    """Private deployment configuration; never return phone numbers in API output."""
    import re
    def phone(key):
        value = re.sub(r"[^0-9]", "", os.getenv(key, ""))
        return "52" + value if len(value) == 10 else value
    monitor = phone("PHYGITAL_MONITOR_PHONE")
    test = phone("PHYGITAL_TEST_PHONE")
    bot = phone("PHYGITAL_BOT_PHONE")
    valid = all(re.fullmatch(r"52[0-9]{10}", x) for x in (monitor, test, bot))
    return {"configured": bool(valid and test != bot and test != monitor),
            "self_monitor": bool(monitor and monitor == bot),
            "alert_route": "admin_dashboard" if monitor and monitor == bot else "not_enabled",
            "test_transport": "disabled",
            "whatsapp_package": "com.whatsapp.w4b",
            "device_model": os.getenv("PHYGITAL_DEVICE_MODEL", "Honor X7d")}

def inspect_tree(tree):
    nodes = tree.get("nodos") or tree.get("nodes") or {}
    root = tree.get("nodo_raiz") or tree.get("root") or "inicio"
    if not isinstance(nodes, dict) or root not in nodes:
        return {"nodes": len(nodes) if isinstance(nodes, dict) else 0, "tested": 0, "failures": 1}
    tested = failures = 0
    for state, node in nodes.items():
        if not isinstance(node, dict):
            failures += 1
            continue
        for key in ("opciones", "rutas", "routes"):
            for edge in node.get(key) or []:
                if not isinstance(edge, dict):
                    failures += 1
                    continue
                dest = edge.get("siguiente") or edge.get("destino") or edge.get("next") or edge.get("destination") or state
                if dest not in nodes:
                    failures += 1
                command = edge.get("comando") or edge.get("command") or edge.get("palabras") or edge.get("keywords") or edge.get("terms") or edge.get("frases") or edge.get("phrases")
                if isinstance(command, list):
                    command = next((x for x in command if isinstance(x, str) and x.strip()), "")
                if not isinstance(command, str) or not command.strip():
                    continue
                import re
                sample = re.split(r"[,;|]", command)[0].strip()
                if not sample:
                    continue
                tested += 1
                try:
                    matched, _, actual, _ = match_response_with_action(tree, state, sample)
                    failures += int(not matched or actual != dest)
                except Exception:
                    failures += 1
    return {"nodes": len(nodes), "tested": tested, "failures": failures}

def run_checks():
    result = {"at": datetime.now(timezone.utc).isoformat(), "database": "error", "trees": [], "bridge": "unknown", "ai_configured": bool(os.getenv("OPENAI_API_KEY") and os.getenv("PHYGITAL_AGENT_MODEL")), "live_chat_tests": "disabled"}
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        result["database"] = "ok"
        for company in db.query(Company).filter(Company.is_active.is_(True)).all():
            result["trees"].append({"company_id": company.id, **inspect_tree(company.decision_tree or {})})
        # Only technical counts. Recent polling is not proof of WhatsApp delivery.
        count = db.execute(text("SELECT count(*) FROM audit_logs WHERE action = :action AND created_at >= :since"), {"action": "local_bridge_manual_poll", "since": datetime.fromtimestamp(time.time()-600, timezone.utc)}).scalar()
        result["bridge"] = "recent_poll" if count else "no_recent_poll_record"
    except Exception:
        result["check_error"] = True
    finally:
        db.close()
    with _lock:
        _history.append(result)
        del _history[:-288]
    return result

def loop():
    while True:
        try:
            run_checks()
        except Exception:
            pass
        time.sleep(300)

def start():
    global _started
    if os.getenv("PHYGITAL_AGENT_ENABLED", "0") != "1" or _started:
        return
    _started = True
    threading.Thread(target=loop, daemon=True, name="phygital-agent").start()

@router.get("/status")
def status():
    with _lock:
        return {"enabled": os.getenv("PHYGITAL_AGENT_ENABLED") == "1", "latest": _history[-1] if _history else None, "history_count": len(_history), "routing": routing_config(), "ai_configured": bool(os.getenv("OPENAI_API_KEY") and os.getenv("PHYGITAL_AGENT_MODEL"))}

@router.post("/run")
def run():
    return run_checks()

@router.post("/diagnose")
def diagnose():
    key, model = os.getenv("OPENAI_API_KEY"), os.getenv("PHYGITAL_AGENT_MODEL")
    if not key or not model:
        raise HTTPException(503, "Configura la clave y modelo de IA en Render")
    with _lock:
        if not _history:
            raise HTTPException(409, "Ejecuta una revisión primero")
        latest = _history[-1]
    # Allowlist only aggregate counts. No company names, messages, phones, tokens or logs.
    summary = {"database": latest["database"], "bridge": latest["bridge"], "tree_count": len(latest["trees"]), "nodes": sum(t["nodes"] for t in latest["trees"]), "tested": sum(t["tested"] for t in latest["trees"]), "failures": sum(t["failures"] for t in latest["trees"]), "check_error": bool(latest.get("check_error"))}
    try:
        response = requests.post("https://api.openai.com/v1/chat/completions", headers={"Authorization": "Bearer " + key}, json={"model": model, "messages": [{"role":"system","content":"Diagnostica estas métricas técnicas en español. Distingue hipótesis de hechos. Sugiere pruebas seguras sin ejecutar cambios."},{"role":"user","content":str(summary)}]}, timeout=30)
        response.raise_for_status()
        return {"diagnosis": response.json()["choices"][0]["message"]["content"]}
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        raise HTTPException(502, "No se pudo completar el diagnóstico de IA")

# This script contains no protected information. Every data endpoint enforces
# the exact primary-admin identity on the server, independently of browser role.
ui_router = APIRouter()
@ui_router.get("/phygital-agent.js")
def agent_js():
    return Response(JS, media_type="application/javascript", headers={"Cache-Control":"no-store"})

JS = r"""
(()=> {
 let activeToken='', panel=null, button=null;
 async function call(path, method='GET'){
   const token=localStorage.getItem('phygital_token')||'';
   const r=await fetch(path,{method,headers:{Authorization:'Bearer '+token},cache:'no-store'});
   if(!r.ok)throw Error('HTTP '+r.status);
   return r.json();
 }
 function remove(){if(panel)panel.remove();if(button)button.remove();panel=null;button=null;}
 async function verify(){
   const token=localStorage.getItem('phygital_token')||'';
   if(!token||token!==activeToken){remove();activeToken=token;}
   if(!token)return;
   try{
     const identity=await call('/api/super-admin/status');
     if(token!==localStorage.getItem('phygital_token'))return;
     if(!identity.is_super_admin){remove();return;}
     if(button)return;
     button=document.createElement('button');button.textContent='Agente AI';
     button.style.cssText='position:fixed;bottom:16px;right:16px;z-index:9000;width:auto;padding:12px;';
     button.onclick=async()=>{
       if(panel){panel.remove();panel=null;return;}
       panel=document.createElement('section');
       panel.style.cssText='position:fixed;inset:6% 5%;overflow:auto;background:#fff;color:#17202a;border:1px solid #999;border-radius:12px;padding:18px;z-index:9001;';
       const title=document.createElement('h2');title.textContent='Phygital Agent AI — Admin';panel.append(title);
       const output=document.createElement('pre');output.style.whiteSpace='pre-wrap';output.textContent='Consultando...';
       for(const [label,path,method] of [['Estado','/api/agent/status','GET'],['Ejecutar revisión','/api/agent/run','POST'],['Diagnosticar con IA','/api/agent/diagnose','POST']]){
         const b=document.createElement('button');b.textContent=label;b.style.width='auto';b.onclick=async()=>{b.disabled=true;try{output.textContent=JSON.stringify(await call(path,method),null,2)}catch(e){output.textContent=e.message}finally{b.disabled=false}};panel.append(b);
       }
       const close=document.createElement('button');close.textContent='Cerrar';close.style.width='auto';close.onclick=()=>{panel.remove();panel=null};panel.append(close,output);document.body.append(panel);
       try{output.textContent=JSON.stringify(await call('/api/agent/status'),null,2)}catch(e){output.textContent=e.message}
     };
     document.body.append(button);
   }catch(_){remove();}
 }
 setInterval(verify,5000);verify();
})();
"""
