"""Opt-in, single-recipient pilot for the linked-device transport.
No production conversation mutations, automatic responses or silent retries.
Session keys, QR and pilot transcript are deliberately ephemeral.
"""
import os
import re
import time
import secrets
import hmac
import threading
from collections import deque
from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel, Field
from .super_admin import require_super_admin
from ..services import whatsapp_central

router = APIRouter(prefix="/api/whatsapp-web/pilot")
_lock = threading.RLock()
_state = {"key": "", "expires": 0, "heartbeat": 0, "connection": "offline",
          "diagnostic": "", "qr": "", "qr_at": 0, "recipient": "", "bot": ""}
_messages = deque(maxlen=200)
_jobs = {}
_seen = deque(maxlen=1000)

def _phone(value):
    value = re.sub(r"[^0-9]", "", value or "")
    return "52" + value if len(value) == 10 else value

def _configured():
    target = _phone(os.getenv("PHYGITAL_TEST_PHONE"))
    bot = _phone(os.getenv("PHYGITAL_BOT_PHONE"))
    return (os.getenv("PHYGITAL_WEB_TEST_ENABLED") == "1"
            and os.getenv("PHYGITAL_AGENT_ADMIN_SECURED") == "1"
            and bool(re.fullmatch(r"[1-9][0-9]{9,14}", target))
            and bool(re.fullmatch(r"[1-9][0-9]{9,14}", bot))
            and target != bot)

def _require_enabled():
    if not _configured():
        raise HTTPException(503, "Piloto deshabilitado: requiere seguridad administrativa y números de prueba privados.")

def _worker(x_phygital_worker: str = Header(default="")):
    _require_enabled()
    with _lock:
        if not _state["key"] or time.time() >= _state["expires"] or not hmac.compare_digest(x_phygital_worker, _state["key"]):
            raise HTTPException(401, "Sesión de prueba inválida")

def _active():
    return bool(_state["key"] and time.time() < _state["expires"] and time.time()-_state["heartbeat"] < 30)

def _snapshot():
    active = _active()
    exited = whatsapp_central.exit_code()
    return {"enabled": _configured(), "connected": active and _state["connection"] == "ready",
            "connection": "error" if exited is not None else (_state["connection"] if active else "offline"),
            "diagnostic": ("worker_exited" if exited is not None else _state["diagnostic"]), "exit_code": exited,
            "qr": _state["qr"] if active and time.time()-_state["qr_at"] < 60 else "",
            "recipient": _state["recipient"], "messages": list(_messages),
            "automatic_replies": False, "android_bridge": "unchanged", "pilot_only": True, "server_worker": whatsapp_central.running(), "runtime_available": whatsapp_central.available()}

class WorkerStatus(BaseModel):
    connection: str
    qr: str = Field(default="", max_length=100000)
    account: str = Field(default="", max_length=32)
    diagnostic: str = Field(default="", max_length=64)

class Inbound(BaseModel):
    provider_id: str = Field(min_length=1, max_length=300)
    sender: str = Field(max_length=32)
    text: str = Field(min_length=1, max_length=5000)

class Outbound(BaseModel):
    text: str = Field(min_length=1, max_length=4000)

class Result(BaseModel):
    job_id: str
    accepted: bool
    provider_id: str = Field(default="", max_length=300)

@router.get("/status")
def status(_=Depends(require_super_admin)):
    with _lock:
        if not _configured():
            return {"enabled": False, "connected": False, "connection": "disabled", "qr": "", "messages": [], "pilot_only": True, "runtime_available": whatsapp_central.available(), "server_worker": whatsapp_central.running()}
        return _snapshot()

@router.post("/start")
def start(_=Depends(require_super_admin)):
    _require_enabled()
    with _lock:
        if whatsapp_central.running():
            return {"started": True, "already_running": True}
        if not whatsapp_central.available():
            raise HTTPException(503, "Runtime de WhatsApp no instalado en Render")
        _state.update(key=secrets.token_urlsafe(32), expires=time.time()+365*24*3600,
                      heartbeat=0, connection="offline", diagnostic="starting", qr="", qr_at=0,
                      recipient=_phone(os.getenv("PHYGITAL_TEST_PHONE")),
                      bot=_phone(os.getenv("PHYGITAL_BOT_PHONE")))
        _jobs.clear(); _messages.clear(); _seen.clear()
        try:
            whatsapp_central.launch(_state["key"])
        except Exception:
            _state.update(key="", expires=0, connection="offline")
            raise HTTPException(503, "No se pudo iniciar el servicio central")
        return {"started": True}

@router.post("/stop")
def stop(_=Depends(require_super_admin)):
    whatsapp_central.stop()
    with _lock:
        _state.update(key="", expires=0, heartbeat=0, connection="offline", qr="", qr_at=0)
        _jobs.clear(); _messages.clear(); _seen.clear()
    return {"stopped": True}

@router.post("/worker/status")
def worker_status(data: WorkerStatus, _=Depends(_worker)):
    if data.connection not in {"initializing", "qr", "ready", "offline", "error"}:
        raise HTTPException(422, "Estado desconocido")
    if data.qr and not re.fullmatch(r"data:image/png;base64,[A-Za-z0-9+/=]+", data.qr):
        raise HTTPException(422, "QR inválido")
    with _lock:
        if data.connection == "ready" and _phone(data.account) != _state["bot"]:
            _state.update(connection="error", qr="", heartbeat=time.time())
            raise HTTPException(403, "Cuenta vinculada distinta del número de bot configurado")
        _state.update(heartbeat=time.time(), diagnostic=data.diagnostic if data.diagnostic in {"starting","loading","qr_generated","ready","auth_failed","disconnected","initialization_failed","unexpected_rejection","qr_encoding_failed"} else "", connection=data.connection, qr=data.qr if data.connection=="qr" else "", qr_at=time.time())
        return {"recipient": _state["recipient"], "bot": _state["bot"]}

@router.post("/worker/inbound")
def inbound(data: Inbound, _=Depends(_worker)):
    with _lock:
        if not _active() or _state["connection"] != "ready" or _phone(data.sender) != _state["recipient"]:
            raise HTTPException(403, "Contacto fuera de la prueba")
        if data.provider_id not in _seen:
            _seen.append(data.provider_id)
            _messages.append({"id": data.provider_id, "direction": "inbound", "text": data.text, "status": "received", "at": time.time()})
        return {"accepted": True}

@router.post("/send")
def send(data: Outbound, _=Depends(require_super_admin)):
    _require_enabled()
    with _lock:
        if not _active() or _state["connection"] != "ready":
            raise HTTPException(409, "Worker no conectado")
        if not data.text.strip():
            raise HTTPException(422, "Mensaje vacío")
        if len(_jobs)>=100:
            raise HTTPException(429, "Cola de prueba llena")
        job_id = secrets.token_hex(16)
        row={"id": job_id, "direction":"outbound", "text":data.text.strip(), "status":"queued", "at":time.time()}
        _messages.append(row)
        _jobs[job_id] = row
        return {"id":job_id, "status":"queued"}

@router.post("/worker/poll")
def poll(_=Depends(_worker)):
    with _lock:
        if not _active() or _state["connection"] != "ready":
            return {"job":None}
        for row in _jobs.values():
            if row["status"]=="queued":
                row["status"]="dispatching"
                return {"job":{"id":row["id"],"text":row["text"],"recipient":_state["recipient"]}}
        return {"job":None}

@router.post("/worker/result")
def result(data: Result, _=Depends(_worker)):
    with _lock:
        row=_jobs.get(data.job_id)
        if not row or row["status"]!="dispatching":
            raise HTTPException(409, "Envío desconocido o ya procesado")
        row["status"]="accepted_by_client" if data.accepted and data.provider_id else "unconfirmed"
        _jobs.pop(data.job_id)
        return {"status":row["status"]}
