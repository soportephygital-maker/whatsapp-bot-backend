"""Opt-in, individual-contact pilot for the linked-device transport.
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
from fastapi import APIRouter, Depends, HTTPException, Header, UploadFile, File
from pydantic import BaseModel, Field
from .super_admin import require_super_admin
from ..services import whatsapp_central
from ..database import SessionLocal
from ..models import Contact, GlobalSetting
from io import BytesIO
from zipfile import ZipFile
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from fastapi.responses import Response

router = APIRouter(prefix="/api/whatsapp-web/pilot")
_lock = threading.RLock()
_state = {"key": "", "expires": 0, "heartbeat": 0, "connection": "offline",
          "diagnostic": "", "qr": "", "qr_at": 0, "recipient": "", "bot": ""}
_messages = deque(maxlen=200)
_jobs = {}
_seen = deque(maxlen=1000)
_enrolled = {}  # Explicitly opted-in contacts for this pilot session only.
MAX_CONTACTS = 20

def _phone(value):
    value = re.sub(r"[^0-9]", "", value or "")
    if re.fullmatch(r"521[0-9]{10}", value):
        value = "52" + value[3:]
    return "52" + value if len(value) == 10 else value

DIRECTORY_KEY = "whatsapp_pilot_directory_v1"
DIRECTORY_HEADERS = ("numero", "tienda", "puesto", "nombre", "notas")
MAX_DIRECTORY = 2000

def _directory():
    with SessionLocal() as db:
        rows = db.query(Contact).filter(Contact.is_active.is_(True)).order_by(Contact.id).all()
        bot = _phone(os.getenv("PHYGITAL_BOT_PHONE"))
        contacts = {_phone(c.phone): {"id": c.id, "phone": _phone(c.phone), "name": c.display_name or "Contacto",
                    "store": "", "position": "", "notes": ""} for c in rows
                    if re.fullmatch(r"52[0-9]{10}", _phone(c.phone)) and _phone(c.phone) != bot}
        setting = db.get(GlobalSetting, DIRECTORY_KEY)
        for row in ((setting.value or {}).get("contacts", []) if setting else []):
            number = row["phone"]
            if number == bot:
                continue
            previous = contacts.get(number)
            contacts[number] = {**row, "id": previous["id"] if previous else -int(number)}
        return sorted(contacts.values(), key=lambda row: (row["name"].casefold(), row["phone"]))

def _parse_directory(payload):
    try:
        with ZipFile(BytesIO(payload)) as archive:
            if len(archive.infolist()) > 200 or sum(i.file_size for i in archive.infolist()) > 15_000_000:
                raise ValueError("Archivo demasiado grande")
        wb = load_workbook(BytesIO(payload), read_only=True, data_only=False, keep_links=False)
        try:
            ws = wb["Directorio"] if "Directorio" in wb.sheetnames else wb.active
            rows = ws.iter_rows(max_col=5, values_only=False)
            header = next(rows, ())
            normalized = tuple(str(c.value or "").strip().lower().replace("ú", "u") for c in header)
            if normalized != DIRECTORY_HEADERS:
                raise ValueError("Encabezados requeridos: Número, Tienda, Puesto, Nombre, Notas")
            result = {}
            bot = _phone(os.getenv("PHYGITAL_BOT_PHONE"))
            for line, cells in enumerate(rows, 2):
                if line > MAX_DIRECTORY + 1:
                    raise ValueError("Máximo 2000 filas por archivo")
                if not any(c.value is not None for c in cells):
                    continue
                if any(c.data_type == "f" for c in cells):
                    raise ValueError(f"Fila {line}: no se admiten fórmulas")
                number, store, position, name, notes = [str(c.value if c.value is not None else "").strip() for c in cells]
                if not re.fullmatch(r"[+0-9 ()-]+", number):
                    raise ValueError(f"Fila {line}: número inválido")
                number = _phone(number)
                if not re.fullmatch(r"52[0-9]{10}", number) or number == bot:
                    raise ValueError(f"Fila {line}: número mexicano inválido o cuenta propia")
                if number in result:
                    raise ValueError(f"Fila {line}: número duplicado")
                if not all((store, position, name)):
                    raise ValueError(f"Fila {line}: tienda, puesto y nombre son obligatorios")
                if any(len(x) > n for x,n in [(store,160),(position,160),(name,160),(notes,1000)]):
                    raise ValueError(f"Fila {line}: campo demasiado largo")
                result[number] = {"phone":number,"store":store,"position":position,"name":name,"notes":notes}
            if not result:
                raise ValueError("El archivo no contiene contactos")
            return list(result.values())
        finally:
            wb.close()
    except ValueError:
        raise
    except Exception:
        raise ValueError("No se pudo leer un archivo .xlsx válido") from None

def _authorized_contacts():
    contacts = {}
    target = _state["recipient"]
    if target and target != _state["bot"]:
        contacts[target] = {"phone": target, "name": "Contacto de prueba"}
    if _enrolled:
        for row in _directory():
            if _enrolled.get(row["phone"]) == row["id"] and row["phone"] != _state["bot"]:
                contacts[row["phone"]] = row
    return contacts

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
    return {"enabled": _configured(), "connected": active and exited is None and _state["connection"] == "ready",
            "connection": "error" if exited is not None else (_state["connection"] if active else "offline"),
            "diagnostic": ("worker_exited" if exited is not None else _state["diagnostic"]), "exit_code": exited,
            "qr": _state["qr"] if active and time.time()-_state["qr_at"] < 60 else "",
            "recipient": _state["recipient"], "messages": list(_messages), "contacts": list(_authorized_contacts().values()),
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
    recipient: str = Field(default="", max_length=32)

class Enroll(BaseModel):
    contact_id: int
    consent_confirmed: bool = False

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

@router.get("/directory")
def directory(_=Depends(require_super_admin)):
    _require_enabled()
    return {"contacts": _directory()}

@router.get("/directory/template")
def directory_template(_=Depends(require_super_admin)):
    wb = Workbook()
    ws = wb.active
    ws.title = "Directorio"
    ws.append(["Número", "Tienda", "Puesto", "Nombre", "Notas"])
    for cell in ws[1]:
        cell.fill = PatternFill("solid", fgColor="176C50")
        cell.font = Font(bold=True, color="FFFFFF")
    for col, width in zip("ABCDE", (21, 32, 28, 34, 60)):
        ws.column_dimensions[col].width = width
    for row in range(2, 102):
        ws.cell(row, 1).number_format = "@"
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = "A1:E101"
    guide = wb.create_sheet("Instrucciones")
    guide.append(["Directorio de contactos Phygital"])
    guide.append(["Número: 10 dígitos mexicanos o +52 seguido de 10 dígitos; como texto."])
    guide.append(["Tienda, Puesto y Nombre: obligatorios. Notas: opcionales."])
    guide.append(["Una fila por número. Sin fórmulas. Máximo 2000 contactos y 2 MB."])
    guide.append(["Importar no autoriza envíos. Habilitar individualmente con consentimiento."])
    guide.column_dimensions["A"].width = 100
    payload = BytesIO()
    wb.save(payload)
    wb.close()
    return Response(payload.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="Directorio_Phygital.xlsx"', "Cache-Control":"no-store"})

@router.post("/directory/import")
async def import_directory(file: UploadFile = File(...), _=Depends(require_super_admin)):
    _require_enabled()
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(422, "Selecciona un archivo .xlsx")
    payload = await file.read(2_000_001)
    if len(payload) > 2_000_000:
        raise HTTPException(413, "Máximo 2 MB")
    try:
        rows = _parse_directory(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    with _lock, SessionLocal() as db:
        setting = db.get(GlobalSetting, DIRECTORY_KEY)
        existing = {r["phone"]:r for r in ((setting.value or {}).get("contacts", []) if setting else [])}
        existing.update({r["phone"]:r for r in rows})
        if len(existing) > MAX_DIRECTORY:
            raise HTTPException(422, "Máximo 2000 contactos en el directorio importado")
        if setting is None:
            setting = GlobalSetting(key=DIRECTORY_KEY)
            db.add(setting)
        setting.value = {"contacts":list(existing.values())}
        db.commit()
    return {"imported":len(rows), "total":len(existing), "authorized_for_send":False}

@router.post("/enroll")
def enroll(data: Enroll, _=Depends(require_super_admin)):
    _require_enabled()
    if not data.consent_confirmed:
        raise HTTPException(422, "Confirma que el contacto aceptó participar en la prueba")
    with _lock:
        if not _active() or _state["connection"] != "ready":
            raise HTTPException(409, "Worker no conectado")
        row = next((r for r in _directory() if r["id"] == data.contact_id), None)
        if not row or row["phone"] == _state["bot"]:
            raise HTTPException(403, "Contacto no autorizado")
        if row["phone"] not in _enrolled and len(_enrolled) >= MAX_CONTACTS:
            raise HTTPException(429, "Límite de contactos de prueba alcanzado")
        _enrolled[row["phone"]] = row["id"]
        return {"contact": row}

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
        _jobs.clear(); _messages.clear(); _seen.clear(); _enrolled.clear()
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
        _jobs.clear(); _messages.clear(); _seen.clear(); _enrolled.clear()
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
        return {"recipient": _state["recipient"], "bot": _state["bot"], "recipients": list(_authorized_contacts())}

@router.post("/worker/inbound")
def inbound(data: Inbound, _=Depends(_worker)):
    with _lock:
        if not _active() or _state["connection"] != "ready" or _phone(data.sender) not in _authorized_contacts():
            raise HTTPException(403, "Contacto fuera de la prueba")
        if data.provider_id not in _seen:
            _seen.append(data.provider_id)
            _messages.append({"id": data.provider_id, "direction": "inbound", "recipient": _phone(data.sender), "text": data.text, "status": "received", "at": time.time()})
        return {"accepted": True}

@router.post("/send")
def send(data: Outbound, _=Depends(require_super_admin)):
    _require_enabled()
    with _lock:
        if not _active() or _state["connection"] != "ready":
            raise HTTPException(409, "Worker no conectado")
        target = _phone(data.recipient) if data.recipient else _state["recipient"]
        if target not in _authorized_contacts():
            raise HTTPException(403, "Contacto fuera de la prueba")
        if not data.text.strip():
            raise HTTPException(422, "Mensaje vacío")
        if len(_jobs)>=100:
            raise HTTPException(429, "Cola de prueba llena")
        job_id = secrets.token_hex(16)
        row={"id": job_id, "direction":"outbound", "recipient":target, "text":data.text.strip(), "status":"queued", "at":time.time()}
        _messages.append(row)
        _jobs[job_id] = row
        return {"id":job_id, "status":"queued"}

@router.post("/worker/poll")
def poll(_=Depends(_worker)):
    with _lock:
        if not _active() or _state["connection"] != "ready":
            return {"job":None}
        allowed = _authorized_contacts()
        for row in list(_jobs.values()):
            if row["status"]=="queued" and row["recipient"] not in allowed:
                row["status"]="unconfirmed"
                _jobs.pop(row["id"], None)
                continue
            if row["status"]=="queued":
                row["status"]="dispatching"
                return {"job":{"id":row["id"],"text":row["text"],"recipient":row["recipient"]}}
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
