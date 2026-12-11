"""Opt-in, individual-contact pilot for the linked-device transport.
No production conversation mutations, automatic responses or silent retries.
Session keys and QR remain ephemeral; messages are stored separately by account.
"""
import os
import re
import time
import secrets
import hmac
import threading
import logging
import base64
import hashlib
import binascii
import warnings
from PIL import Image, ImageOps, UnidentifiedImageError
from fastapi import APIRouter, Depends, HTTPException, Header, UploadFile, File
from pydantic import BaseModel, Field
from .super_admin import require_super_admin
from ..auth import get_current_user
from ..services.user_access import allowed_company_ids, permissions_for_user, has_permission, can_access_company
from ..services import whatsapp_central, whatsapp_web_chatbot as web_bot
from ..database import SessionLocal
from ..models import User, Company, Conversation, Contact, GlobalSetting, WhatsAppPilotMessage, WhatsAppPilotAccount, WhatsAppPilotAlert, WhatsAppWebThread, WhatsAppWebPhoto, Message, SupportTicket, Store, ConversationChannel, HelpRequest, CaseAttachment, AuditLog
from datetime import datetime, timezone
from io import BytesIO
from zipfile import ZipFile
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from fastapi.responses import Response
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

router = APIRouter(prefix="/api/whatsapp-web/pilot")
_lock = threading.RLock()
_state = {"key": "", "expires": 0, "heartbeat": 0, "connection": "offline",
          "diagnostic": "", "qr": "", "qr_at": 0, "recipient": "", "bot": "", "pending_account": "", "approval_id": ""}
_jobs = {}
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

def _directory(include_inactive=False):
    with SessionLocal() as db:
        rows = db.query(Contact).order_by(Contact.id).all()
        bot = _account()
        contacts = {_phone(c.phone): {"id": c.id, "phone": _phone(c.phone), "name": c.display_name or "Contacto",
                    "store": "", "position": "", "notes": "", "company": "", "active": bool(c.is_active)} for c in rows
                    if re.fullmatch(r"52[0-9]{10}", _phone(c.phone)) and _phone(c.phone) != bot}
        setting = db.get(GlobalSetting, DIRECTORY_KEY)
        for row in ((setting.value or {}).get("contacts", []) if setting else []):
            number = row["phone"]
            if number == bot:
                continue
            previous = contacts.get(number)
            contacts[number] = {**row, "id": previous["id"] if previous else -int(number),
                                "company": row.get("company", ""),
                                "active": bool(row.get("active", True)) and (previous is None or previous["active"])}
        excluded = set((setting.value or {}).get("excluded", [])) if setting else set()
        return sorted((c for c in contacts.values() if c["phone"] not in excluded and (include_inactive or c["active"])), key=lambda row: (row["name"].casefold(), row["phone"]))

def _parse_directory(payload):
    try:
        with ZipFile(BytesIO(payload)) as archive:
            if len(archive.infolist()) > 200 or sum(i.file_size for i in archive.infolist()) > 15_000_000:
                raise ValueError("Archivo demasiado grande")
        wb = load_workbook(BytesIO(payload), read_only=True, data_only=False, keep_links=False)
        try:
            ws = wb["Directorio"] if "Directorio" in wb.sheetnames else wb.active
            rows = ws.iter_rows(max_col=6, values_only=False)
            header = next(rows, ())
            normalized = tuple(str(c.value or "").strip().lower().replace("ú", "u") for c in header)
            if normalized[:5] != DIRECTORY_HEADERS or normalized[5:] not in (("",), ("empresa",)):
                raise ValueError("Encabezados requeridos: Número, Tienda, Puesto, Nombre, Notas")
            result = {}
            bot = _account()
            for line, cells in enumerate(rows, 2):
                if line > MAX_DIRECTORY + 1:
                    raise ValueError("Máximo 2000 filas por archivo")
                if not any(c.value is not None for c in cells):
                    continue
                if any(c.data_type == "f" for c in cells):
                    raise ValueError(f"Fila {line}: no se admiten fórmulas")
                number, store, position, name, notes, company = [str(c.value if c.value is not None else "").strip() for c in cells]
                if not re.fullmatch(r"[+0-9 ()-]+", number):
                    raise ValueError(f"Fila {line}: número inválido")
                number = _phone(number)
                if not re.fullmatch(r"52[0-9]{10}", number) or number == bot:
                    raise ValueError(f"Fila {line}: número mexicano inválido o cuenta propia")
                if number in result:
                    raise ValueError(f"Fila {line}: número duplicado")
                if not all((store, position, name)):
                    raise ValueError(f"Fila {line}: tienda, puesto y nombre son obligatorios")
                if any(len(x) > n for x,n in [(store,160),(position,160),(name,160),(notes,1000),(company,160)]):
                    raise ValueError(f"Fila {line}: campo demasiado largo")
                result[number] = {"phone":number,"store":store,"position":position,"name":name,"notes":notes}
                if company:
                    result[number]["company"] = company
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
    if not _state["bot"] or _state["connection"] != "ready":
        return {}
    contacts = {}
    target = _state["recipient"]
    if target and target != _state["bot"]:
        contacts[target] = {"phone": target, "name": "Contacto de prueba"}
    if _enrolled:
        for row in _directory():
            if _enrolled.get(row["phone"]) == row["id"] and row["phone"] != _state["bot"]:
                contacts[row["phone"]] = row
    account = _state["bot"]
    with SessionLocal() as db:
        inbound_numbers = [r[0] for r in db.query(WhatsAppWebThread.recipient).filter_by(account=account,inbound_seen=True).all()]
        setting = db.get(GlobalSetting,DIRECTORY_KEY)
        excluded = set((setting.value or {}).get("excluded", [])) if setting else set()
        if setting:
            excluded.update(r["phone"] for r in (setting.value or {}).get("contacts",[]) if not r.get("active",True))
    for number in inbound_numbers:
        if number != account and number not in excluded:
            contacts.setdefault(number,{"phone":number,"name":"Contacto entrante"})
    return contacts

def _account():
    # Last approved account is a history namespace, not a worker credential.
    with SessionLocal() as db:
        row = db.get(WhatsAppPilotAccount, 1)
        return row.phone if row else _phone(os.getenv("PHYGITAL_BOT_PHONE"))

def _remember_account(number):
    with SessionLocal() as db:
        row = db.get(WhatsAppPilotAccount, 1)
        if row is None:
            row = WhatsAppPilotAccount(id=1, phone=number)
            db.add(row)
        row.phone = number
        row.approved_at = datetime.utcnow()
        db.commit()

ALERT_KEY = "whatsapp_pilot_alert_config_v1"
ALERT_INTERVAL = 300
ALERT_CODES = {
    "worker_exit": "El puente de WhatsApp se cerró inesperadamente.",
    "heartbeat_lost": "Se perdió la comunicación con el puente de WhatsApp.",
    "connection_error": "El puente de WhatsApp reportó un error de conexión.",
    "send_failed": "Un mensaje de WhatsApp no pudo confirmarse.",
}
_alert_thread = None
_alert_stop = threading.Event()

def _alert_config(db):
    setting = db.get(GlobalSetting, ALERT_KEY)
    return setting, dict(setting.value or {}) if setting else {}

def _alert_enabled(config, account, target):
    return bool(config.get("enabled") and config.get("account") == account
                and config.get("recipient") == target and target and target != account)

def _record_alert(db, account, target, code, now):
    previous = db.query(WhatsAppPilotAlert).filter_by(account=account, recipient=target, code=code).order_by(
                WhatsAppPilotAlert.id.desc()).first()
    if previous and (previous.status == "pending" or now-previous.created_at < ALERT_INTERVAL):
        return
    db.add(WhatsAppPilotAlert(account=account, recipient=target, code=code, status="pending", created_at=now))

def _monitor_alerts():
    if not _configured():
        return
    with _lock:
        now = time.time()
        account = _account()
        target = _phone(os.getenv("PHYGITAL_TEST_PHONE"))
        ready = bool(_active() and _state["connection"] == "ready" and _state["bot"] == account
                     and whatsapp_central.running() and whatsapp_central.exit_code() is None)
        with SessionLocal() as db:
            setting, config = _alert_config(db)
            if not _alert_enabled(config, account, target):
                return
            if ready:
                if not config.get("expected") or config.get("fault"):
                    config.update(expected=True, fault="")
                    setting.value = config
            elif config.get("expected"):
                code = ("worker_exit" if whatsapp_central.exit_code() is not None else
                        "connection_error" if _state["connection"] in ("error","offline") else
                        "heartbeat_lost" if not _state["key"] or not _active() else "")
                if code and not config.get("fault"):
                    _record_alert(db, account, target, code, now)
                    config["fault"] = code
                    setting.value = config
            db.commit()
            # An outage is recorded even without a working channel. Send only after recovery.
            if not ready or target not in _authorized_contacts() or len(_jobs) >= 100:
                return
            if now-float(config.get("last_dispatch",0)) < ALERT_INTERVAL:
                return
            event = db.query(WhatsAppPilotAlert).filter_by(account=account,recipient=target,status="pending").order_by(
                        WhatsAppPilotAlert.id).first()
            if not event:
                return
            job_id = secrets.token_hex(16)
            stamp = datetime.utcfromtimestamp(event.created_at).strftime("%Y-%m-%d %H:%M UTC")
            text = "[ALERTA PHYGITAL] " + ALERT_CODES[event.code] + " Detectado: " + stamp + ". Revisa el panel de WhatsApp en Phygital."
            row = {"id":job_id,"direction":"outbound","recipient":target,"text":text,"status":"queued","at":now}
            db.add(WhatsAppPilotMessage(account=account,message_key=job_id,direction="outbound",recipient=target,text=text,status="queued",at=now))
            event.status="queued"
            event.job_key=job_id
            config["last_dispatch"]=now
            setting.value=config
            db.commit()
            _jobs[job_id]=row

def start_alert_monitor():
    global _alert_thread
    if _alert_thread and _alert_thread.is_alive():
        return
    _alert_stop.clear()
    def loop():
        while not _alert_stop.wait(15):
            try:
                _monitor_alerts()
            except Exception:
                logging.getLogger(__name__).warning("WhatsApp alert monitor unavailable")
    _alert_thread=threading.Thread(target=loop,name="whatsapp-pilot-alerts",daemon=True)
    _alert_thread.start()

def stop_alert_monitor():
    _alert_stop.set()

def _manual_stop_alerts():
    with SessionLocal() as db:
        setting, config = _alert_config(db)
        if setting and config.get("expected"):
            config.update(expected=False,fault="")
            setting.value=config
            db.commit()

class AlertConfig(BaseModel):
    enabled: bool

@router.get("/alerts")
def alert_status(_=Depends(require_super_admin)):
    _require_enabled()
    with _lock, SessionLocal() as db:
        account=_account()
        target=_phone(os.getenv("PHYGITAL_TEST_PHONE"))
        _,config=_alert_config(db)
        rows=db.query(WhatsAppPilotAlert).filter_by(account=account,recipient=target).order_by(
            WhatsAppPilotAlert.id.desc()).limit(15).all()
        return {"enabled":_alert_enabled(config,account,target),"recipient":target,
                "events":[{"code":r.code,"description":ALERT_CODES.get(r.code,r.code),"status":r.status,"at":r.created_at} for r in rows]}

@router.put("/alerts")
def configure_alerts(data: AlertConfig, _=Depends(require_super_admin)):
    _require_enabled()
    with _lock, SessionLocal() as db:
        account=_account()
        target=_phone(os.getenv("PHYGITAL_TEST_PHONE"))
        if data.enabled and (not _active() or _state["connection"]!="ready" or _state["bot"]!=account
                             or target not in _authorized_contacts()):
            raise HTTPException(409,"Vincula y autoriza WhatsApp antes de activar las alertas")
        setting, config=_alert_config(db)
        if setting is None:
            setting=GlobalSetting(key=ALERT_KEY)
            db.add(setting)
        if not data.enabled:
            db.query(WhatsAppPilotAlert).filter_by(account=account,recipient=target,status="pending").update(
                {"status":"cancelled"},synchronize_session=False)
            for job_id,row in list(_jobs.items()):
                if row["status"]=="queued" and db.query(WhatsAppPilotAlert).filter_by(account=account,job_key=job_id).first():
                    saved=db.query(WhatsAppPilotMessage).filter_by(account=account,direction="outbound",message_key=job_id).one()
                    saved.status="unconfirmed"
                    db.query(WhatsAppPilotAlert).filter_by(account=account,job_key=job_id).update({"status":"cancelled"},synchronize_session=False)
                    _jobs.pop(job_id,None)
        setting.value={"enabled":data.enabled,"account":account,"recipient":target,"expected":data.enabled,
                       "fault":"","last_dispatch":config.get("last_dispatch",0)}
        db.commit()
    return alert_status(None)


MAX_PHOTO_BYTES = 8 * 1024 * 1024
MAX_PHOTO_B64 = 4 * ((MAX_PHOTO_BYTES + 2) // 3)
MAX_PHOTO_PIXELS = 24_000_000

def _normalize_photo(encoded):
    """Decode and validate actual image bytes; never accept SVG/HTML or arbitrary MIME."""
    if not encoded:
        return None
    try:
        raw=base64.b64decode(encoded,validate=True)
        if not raw or len(raw)>MAX_PHOTO_BYTES:
            return None
        with warnings.catch_warnings():
            warnings.simplefilter("error",Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as img:
                if img.format not in ("JPEG","PNG","WEBP") or img.width*img.height>MAX_PHOTO_PIXELS:
                    return None
                # Store a sanitized display copy: remove EXIF and cap large images.
                img=ImageOps.exif_transpose(img)
                img.thumbnail((2048,2048),Image.Resampling.LANCZOS)
                if img.mode in ("RGBA","LA") or "transparency" in img.info:
                    rgba=img.convert("RGBA")
                    background=Image.new("RGB",rgba.size,"white")
                    background.paste(rgba,mask=rgba.getchannel("A"))
                    img=background
                else:
                    img=img.convert("RGB")
                output=BytesIO()
                img.save(output,format="JPEG",quality=88,optimize=True)
                return output.getvalue()
    except (ValueError, OSError, binascii.Error, Image.DecompressionBombError, Image.DecompressionBombWarning, UnidentifiedImageError):
        return None

def _photo_metadata(db,rows):
    ids=[row.id for row in rows]
    if not ids:
        return {}
    return {i:{"content_type":mime,"size_bytes":size} for i,mime,size in db.query(
        WhatsAppWebPhoto.message_id,WhatsAppWebPhoto.content_type,WhatsAppWebPhoto.size_bytes
    ).filter(WhatsAppWebPhoto.message_id.in_(ids)).all()}

def _message_dict(row,photos=None):
    photo=(photos or {}).get(row.id)
    return {"id": row.message_key, "cursor": row.id, "direction": row.direction,
            "recipient": row.recipient, "text": row.text, "status": row.status, "at": row.at,
            "photo":photo}

def _save_message(row,photo=None):
    account=_account()
    with SessionLocal() as db:
        saved=WhatsAppPilotMessage(account=account, message_key=row["id"], direction=row["direction"],
                   recipient=row["recipient"], text=row["text"], status=row["status"], at=row["at"])
        db.add(saved)
        try:
            db.flush()
            if photo:
                db.add(WhatsAppWebPhoto(message_id=saved.id,content_type="image/jpeg",size_bytes=len(photo),data=photo))
            db.commit()
        except IntegrityError:
            db.rollback()
            if row["direction"] == "inbound" and db.query(WhatsAppPilotMessage).filter_by(
                    account=account, direction="inbound", message_key=row["id"]).first():
                return False
            raise
    return True

def _save_status(row, status):
    account = _account()
    with SessionLocal() as db:
        saved = db.query(WhatsAppPilotMessage).filter_by(account=account, direction="outbound",
                    message_key=row["id"]).one()
        saved.status = status
        if row.get("core_message_id"):
            core=db.get(Message,row["core_message_id"])
            if core:
                core.raw_payload={**(core.raw_payload or {}),"delivery_status":status}
        alert=db.query(WhatsAppPilotAlert).filter_by(account=account,job_key=row['id']).first()
        if alert:
            alert.status=status
        elif status == 'unconfirmed':
            _,config=_alert_config(db)
            target=_phone(os.getenv('PHYGITAL_TEST_PHONE'))
            if _alert_enabled(config,account,target):
                _record_alert(db,account,target,'send_failed',time.time())
        db.commit()
    row["status"] = status

def _interrupt_jobs():
    account = _account()
    # Never replay uncertain sends after a stop, crash or new deployment.
    with SessionLocal() as db:
        db.query(WhatsAppPilotMessage).filter(
            WhatsAppPilotMessage.account == account,
            WhatsAppPilotMessage.status.in_(("queued", "dispatching"))
        ).update({"status":"unconfirmed"}, synchronize_session=False)
        db.query(WhatsAppPilotAlert).filter(WhatsAppPilotAlert.account==account,WhatsAppPilotAlert.status.in_(("queued","dispatching"))).update({"status":"unconfirmed"},synchronize_session=False)
        db.commit()
    _jobs.clear()

def _history_context():
    with SessionLocal() as db:
        newest = db.query(func.max(WhatsAppPilotMessage.id).label("latest_id")).filter_by(account=_account()).group_by(
                    WhatsAppPilotMessage.recipient).subquery()
        rows = db.query(WhatsAppPilotMessage).filter(WhatsAppPilotMessage.id.in_(db.query(newest.c.latest_id))).order_by(
                    WhatsAppPilotMessage.id.desc()).all()
        photos=_photo_metadata(db,rows)
        previews = [_message_dict(row,photos) for row in rows]
    allowed = _authorized_contacts()
    contacts = {n:{**c,"can_send":True} for n,c in allowed.items()}
    if previews:
        directory = {c["phone"]:c for c in _directory()}
        for row in previews:
            number = row["recipient"]
            if number not in contacts:
                contacts[number] = {**directory.get(number, {"phone":number,"name":"Contacto archivado"}),"can_send":False}
    account=_account()
    with SessionLocal() as db:
        rows={r.recipient:r for r in db.query(WhatsAppWebThread).filter_by(account=account).all()}
        for number,c in contacts.items():
            c.update(web_bot.view(rows.get(number),time.time()))
    return list(contacts.values()), previews

@router.get("/history")
def history(recipient: str, before: int = 0, _=Depends(require_super_admin)):
    _require_enabled()
    number = _phone(recipient)
    if not re.fullmatch(r"[1-9][0-9]{9,14}", number) or before < 0:
        raise HTTPException(422, "Consulta de historial inválida")
    with SessionLocal() as db:
        account = _account()
        query = db.query(WhatsAppPilotMessage).filter_by(account=account, recipient=number)
        if before:
            query = query.filter(WhatsAppPilotMessage.id < before)
        rows = query.order_by(WhatsAppPilotMessage.id.desc()).limit(101).all()
        page = rows[:100]
        photos=_photo_metadata(db,page)
        return {"account": account, "revision": _history_revision(db,account), "messages":[_message_dict(row,photos) for row in reversed(page)],
                "next_before":page[-1].id if len(rows)>100 else None}

def _configured():
    target = _phone(os.getenv("PHYGITAL_TEST_PHONE"))
    return (os.getenv("PHYGITAL_WEB_TEST_ENABLED") == "1"
            and os.getenv("PHYGITAL_AGENT_ADMIN_SECURED") == "1"
            and bool(re.fullmatch(r"52[0-9]{10}", target)))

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

def _web_bot_enabled():
    account=_account()
    with SessionLocal() as db:
        return bool(web_bot.selected_stores(db,account))

def _snapshot():
    active = _active()
    exited = whatsapp_central.exit_code()
    contacts, previews = _history_context()
    return {"enabled": _configured(), "connected": active and exited is None and _state["connection"] == "ready",
            "connection": "error" if exited is not None else (_state["connection"] if active else "offline"),
            "diagnostic": ("worker_exited" if exited is not None and _state["diagnostic"] not in {"initialization_timeout","initialization_failed"} else _state["diagnostic"]), "exit_code": exited,
            "qr": _state["qr"] if active and time.time()-_state["qr_at"] < 60 else "",
            "recipient": _state["recipient"], "account": _account(), "pending_account": _state["pending_account"] if active and exited is None and _state["connection"] == "approval_pending" else "",
            "approval_id": _state["approval_id"] if active and exited is None and _state["connection"] == "approval_pending" else "", "messages": previews, "contacts": contacts, "history_persistent": True,
            "automatic_replies": _web_bot_enabled(), "android_bridge": "unchanged", "pilot_only": True, "server_worker": whatsapp_central.running(), "runtime_available": whatsapp_central.available()}

class WorkerStatus(BaseModel):
    connection: str
    qr: str = Field(default="", max_length=100000)
    account: str = Field(default="", max_length=32)
    diagnostic: str = Field(default="", max_length=64)

class LinkApproval(BaseModel):
    account: str = Field(min_length=10, max_length=32)
    approval_id: str = Field(min_length=1, max_length=64)

class Inbound(BaseModel):
    provider_id: str = Field(min_length=1, max_length=300)
    sender: str = Field(max_length=32)
    text: str = Field(default="", max_length=5000)
    is_photo: bool = False
    photo_b64: str = Field(default="",max_length=MAX_PHOTO_B64)

class Outbound(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    recipient: str = Field(default="", max_length=32)
    account: str = Field(default="", max_length=32)

class DirectoryContact(BaseModel):
    phone: str = Field(min_length=10, max_length=32)
    name: str = Field(min_length=1, max_length=160)
    store: str = Field(min_length=1, max_length=160)
    position: str = Field(min_length=1, max_length=160)
    company: str = Field(default="", max_length=160)
    notes: str = Field(default="", max_length=1000)

class DeleteConfirmation(BaseModel):
    confirmation: str = Field(max_length=32)

class HistoryDeletion(DeleteConfirmation):
    account: str = Field(min_length=10,max_length=32)
    recipient: str = Field(default="",max_length=32)
    cursor: int | None = Field(default=None,gt=0)

def _confirm_delete(data):
    if data.confirmation != "ELIMINAR":
        raise HTTPException(422,"Escribe ELIMINAR para confirmar")

def _history_revision(db, account):
    setting=db.get(GlobalSetting,"wa_history_revision_"+account)
    return (setting.value or {}).get("revision","") if setting else ""

@router.post("/history/delete")
def delete_history(data: HistoryDeletion, _=Depends(require_super_admin)):
    _require_enabled()
    _confirm_delete(data)
    with _lock:
        account=_account()
        if data.account != account:
            raise HTTPException(409,"La cuenta cambió; actualiza el panel")
        if data.cursor is not None and not data.recipient:
            raise HTTPException(422,"Selecciona la conversación del mensaje")
        number=_phone(data.recipient)
        if data.recipient and not re.fullmatch(r"[1-9][0-9]{9,14}",number):
            raise HTTPException(422,"Número inválido")
        with SessionLocal() as db:
            query=db.query(WhatsAppPilotMessage).filter_by(account=account)
            if number:
                query=query.filter_by(recipient=number)
            if data.cursor is not None:
                query=query.filter_by(id=data.cursor)
            if query.filter(WhatsAppPilotMessage.status.in_(("queued","dispatching"))).first():
                raise HTTPException(409,"Hay mensajes pendientes; espera a que terminen antes de eliminar")
            db.query(WhatsAppWebPhoto).filter(WhatsAppWebPhoto.message_id.in_(query.with_entities(WhatsAppPilotMessage.id))).delete(synchronize_session=False)
            deleted=query.delete(synchronize_session=False)
            key="wa_history_revision_"+account
            setting=db.get(GlobalSetting,key)
            if setting is None:
                setting=GlobalSetting(key=key)
                db.add(setting)
            setting.value={"revision":secrets.token_hex(16)}
            db.commit()
            return {"deleted":deleted,"revision":setting.value["revision"]}

@router.post("/alerts/delete-history")
def delete_alert_history(data: DeleteConfirmation, _=Depends(require_super_admin)):
    _require_enabled()
    _confirm_delete(data)
    with _lock:
        account=_account()
        target=_phone(os.getenv("PHYGITAL_TEST_PHONE"))
        with SessionLocal() as db:
            query=db.query(WhatsAppPilotAlert).filter_by(account=account,recipient=target)
            if query.filter(WhatsAppPilotAlert.status.in_(("queued","dispatching"))).first():
                raise HTTPException(409,"Hay alertas en envío; inténtalo después")
            deleted=query.delete(synchronize_session=False)
            db.commit()
            return {"deleted":deleted}

class DirectoryActive(BaseModel):
    active: bool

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

def _write_directory_row(row):
    with SessionLocal() as db:
        setting = db.get(GlobalSetting, DIRECTORY_KEY)
        existing = {r["phone"]:r for r in ((setting.value or {}).get("contacts", []) if setting else [])}
        existing[row["phone"]] = row
        if len(existing) > MAX_DIRECTORY:
            raise HTTPException(422, "Máximo 2000 contactos administrados")
        if setting is None:
            setting = GlobalSetting(key=DIRECTORY_KEY)
            db.add(setting)
        setting.value = {**(setting.value or {}), "contacts":list(existing.values()), "excluded":[n for n in (setting.value or {}).get("excluded",[]) if n != row["phone"]]}
        db.commit()

def _manual_contact(data):
    if not re.fullmatch(r"[+0-9 ()-]+", data.phone):
        raise HTTPException(422, "Número inválido")
    number = _phone(data.phone)
    if not re.fullmatch(r"52[0-9]{10}", number) or number == _account():
        raise HTTPException(422, "Número mexicano inválido o cuenta propia")
    row = {key: value.strip() for key, value in data.model_dump().items()}
    row["phone"] = number
    if not all(row[key] for key in ("name", "store", "position")):
        raise HTTPException(422, "Nombre, tienda y puesto son obligatorios")
    return row

@router.get("/directory/manage")
def directory_manage(_=Depends(require_super_admin)):
    _require_enabled()
    with _lock:
        return {"contacts": _directory(include_inactive=True), "protected_phone": _phone(os.getenv("PHYGITAL_TEST_PHONE"))}

@router.post("/directory/contact")
def create_directory_contact(data: DirectoryContact, _=Depends(require_super_admin)):
    _require_enabled()
    row = _manual_contact(data)
    with _lock:
        if any(c["phone"] == row["phone"] for c in _directory(include_inactive=True)):
            raise HTTPException(409, "El número ya existe; utiliza Editar contacto")
        _write_directory_row({**row, "active":True})
        contact = next(c for c in _directory() if c["phone"] == row["phone"])
        return {"contact":contact}

@router.put("/directory/contact/{number}")
def edit_directory_contact(number: str, data: DirectoryContact, _=Depends(require_super_admin)):
    _require_enabled()
    row = _manual_contact(data)
    if number != row["phone"]:
        raise HTTPException(422, "El número identifica el historial; registra otro contacto para cambiarlo")
    with _lock:
        current = next((c for c in _directory(include_inactive=True) if c["phone"] == number), None)
        if not current:
            raise HTTPException(404, "Contacto no encontrado")
        _write_directory_row({**row, "active":current["active"]})
        return {"contact":next(c for c in _directory(include_inactive=True) if c["phone"] == number)}

@router.put("/directory/contact/{number}/active")
def set_directory_contact_active(number: str, data: DirectoryActive, _=Depends(require_super_admin)):
    _require_enabled()
    with _lock:
        current = next((c for c in _directory(include_inactive=True) if c["phone"] == number), None)
        if not current:
            raise HTTPException(404, "Contacto no encontrado")
        if number == _phone(os.getenv("PHYGITAL_TEST_PHONE")):
            raise HTTPException(409, "El contacto de prueba configurado no se modifica desde este control")
        row = {key:current.get(key, "") for key in ("phone","name","store","position","company","notes")}
        _write_directory_row({**row,"active":data.active})
        _enrolled.pop(number,None)
        return {"contact":next(c for c in _directory(include_inactive=True) if c["phone"] == number)}

@router.post("/directory/contact/{number}/delete")
def delete_directory_contact(number: str, data: DeleteConfirmation, _=Depends(require_super_admin)):
    _require_enabled()
    _confirm_delete(data)
    with _lock:
        if number == _phone(os.getenv("PHYGITAL_TEST_PHONE")):
            raise HTTPException(409,"El número de prueba está reservado por la configuración del sistema")
        current=next((c for c in _directory(include_inactive=True) if c["phone"]==number),None)
        if not current:
            raise HTTPException(404,"Contacto no encontrado")
        if any(row["recipient"]==number for row in _jobs.values()):
            raise HTTPException(409,"Hay envíos pendientes para este contacto")
        with SessionLocal() as db:
            setting=db.get(GlobalSetting,DIRECTORY_KEY)
            if setting is None:
                setting=GlobalSetting(key=DIRECTORY_KEY)
                db.add(setting)
            value=dict(setting.value or {})
            value["contacts"]=[r for r in value.get("contacts",[]) if r["phone"]!=number]
            # A synced contact belongs to the shared core directory; remove it from
            # this workspace without deleting records used by other modules.
            value["excluded"]=sorted(set(value.get("excluded",[]))|{number})
            setting.value=value
            db.commit()
        _enrolled.pop(number,None)
        return {"deleted":True,"history_preserved":True}

@router.get("/directory/export")
def directory_export(_=Depends(require_super_admin)):
    _require_enabled()
    wb = Workbook()
    ws = wb.active
    ws.title = "Directorio"
    ws.append(["Número", "Tienda", "Puesto", "Nombre", "Notas", "Empresa"])
    with _lock:
        rows = _directory()
    for row in rows:
        ws.append([str(row.get(k,"")) for k in ("phone","store","position","name","notes","company")])
        for cell in ws[ws.max_row]:
            cell.data_type = "s"
        ws.cell(ws.max_row,1).number_format = "@"
    for cell in ws[1]:
        cell.fill = PatternFill("solid", fgColor="176C50")
        cell.font = Font(bold=True,color="FFFFFF")
    for col,width in zip("ABCDEF",(21,32,28,34,60,32)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    guide = wb.create_sheet("Instrucciones")
    guide.append(["Exportación de contactos activos. Completa tienda y puesto si faltan antes de importar."])
    guide.column_dimensions["A"].width = 100
    payload = BytesIO()
    wb.save(payload)
    wb.close()
    return Response(payload.getvalue(),media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="Directorio_Phygital_Actual.xlsx"', "Cache-Control":"no-store"})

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
    guide.append(["Importar no envía mensajes. Los usuarios con permiso de envío pueden seleccionar contactos individualmente."])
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
        for row in rows:
            previous = existing.get(row["phone"], {})
            existing[row["phone"]] = {**previous, **row, "active": previous.get("active", True)}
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
    return _open_directory_contact(data.contact_id)

def _open_directory_contact(contact_id: int):
    _require_enabled()
    with _lock:
        if not _active() or _state["connection"] != "ready":
            raise HTTPException(409, "Worker no conectado")
        row = next((r for r in _directory() if r["id"] == contact_id), None)
        if not row or row["phone"] == _state["bot"]:
            raise HTTPException(403, "Contacto no autorizado")
        if row["phone"] not in _enrolled and len(_enrolled) >= MAX_CONTACTS:
            raise HTTPException(429, "Límite de contactos habilitados por sesión alcanzado")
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
                      bot="", pending_account="", approval_id="")
        _interrupt_jobs(); _enrolled.clear()
        try:
            whatsapp_central.launch(_state["key"])
        except Exception:
            _state.update(key="", expires=0, connection="offline")
            raise HTTPException(503, "No se pudo iniciar el servicio central")
        return {"started": True}

@router.post("/stop")
def stop(_=Depends(require_super_admin)):
    with _lock:
        _manual_stop_alerts()
        whatsapp_central.stop()
        _state.update(key="", expires=0, heartbeat=0, connection="offline", qr="", qr_at=0, bot="", pending_account="", approval_id="")
        _interrupt_jobs(); _enrolled.clear()
    return {"stopped": True}

@router.post("/approve-link")
def approve_link(data: LinkApproval, _=Depends(require_super_admin)):
    _require_enabled()
    with _lock:
        number = _phone(data.account)
        if not _active() or whatsapp_central.exit_code() is not None or _state["connection"] != "approval_pending":
            raise HTTPException(409, "No hay una vinculación pendiente")
        if not re.fullmatch(r"[+0-9 ()-]+", data.account) or not re.fullmatch(r"52[0-9]{10}", number):
            raise HTTPException(422, "Confirma el número mexicano de WhatsApp Business")
        if number != _state["pending_account"] or not hmac.compare_digest(data.approval_id, _state["approval_id"]):
            raise HTTPException(409, "La cuenta detectada cambió o no coincide con el número confirmado")
        if number == _state["recipient"]:
            raise HTTPException(422, "La cuenta vinculada no puede ser el contacto de prueba")
        # Finish old jobs before switching history namespaces. No automatic replay.
        _interrupt_jobs()
        _remember_account(number)
        _interrupt_jobs()
        _enrolled.clear()
        _state.update(bot=number, pending_account="", approval_id="", connection="initializing", diagnostic="starting")
        return {"approved":True, "account":number}

@router.post("/worker/status")
def worker_status(data: WorkerStatus, _=Depends(_worker)):
    if data.connection not in {"initializing", "qr", "ready", "offline", "error"}:
        raise HTTPException(422, "Estado desconocido")
    if data.qr and not re.fullmatch(r"data:image/png;base64,[A-Za-z0-9+/=]+", data.qr):
        raise HTTPException(422, "QR inválido")
    with _lock:
        if data.connection == "ready":
            number = _phone(data.account)
            if not re.fullmatch(r"52[0-9]{10}", number):
                _state.update(connection="error", diagnostic="account_unverified", qr="", heartbeat=time.time(),
                              pending_account="", approval_id="")
                return {"recipient": "", "bot": "", "recipients": [], "approved": False}
            if _state["bot"] and number != _state["bot"]:
                _state.update(connection="error", diagnostic="account_changed", qr="", heartbeat=time.time(),
                              pending_account="", approval_id="")
                raise HTTPException(403, "La cuenta autorizada cambió; vincula nuevamente como admin")
            if not _state["bot"]:
                if number != _state["pending_account"] or not _state["approval_id"]:
                    _state.update(pending_account=number, approval_id=secrets.token_urlsafe(24))
                _state.update(connection="approval_pending", diagnostic="admin_approval_required", qr="", heartbeat=time.time())
                return {"recipient": "", "bot": "", "recipients": [], "approved": False}
        else:
            _state.update(pending_account="", approval_id="")
            if data.connection == "qr" and _state["bot"]:
                _interrupt_jobs()
                _enrolled.clear()
                _state["bot"] = ""
        _state.update(heartbeat=time.time(), diagnostic=data.diagnostic if data.diagnostic in {"starting","loading","qr_generated","ready","auth_failed","disconnected","initialization_failed","initialization_timeout","unexpected_rejection","qr_encoding_failed"} else "", connection=data.connection, qr=data.qr if data.connection=="qr" else "", qr_at=time.time())
        approved = bool(_state["bot"] and _state["connection"] == "ready")
        return {"recipient": _state["recipient"], "bot": _state["bot"], "recipients": list(_authorized_contacts()), "approved": approved, "accept_inbound": approved and _web_bot_enabled()}

@router.post("/worker/inbound")
def inbound(data: Inbound, _=Depends(_worker)):
    with _lock:
        if not _active() or _state["connection"] != "ready":
            return {"accepted": False, "reason": "offline"}
        account=_state["bot"]
        number=_phone(data.sender)
        if not re.fullmatch(r"52[0-9]{10}",number) or number==account:
            return {"accepted": False, "reason": "invalid_sender"}
        with SessionLocal() as db:
            stores=web_bot.selected_stores(db,account)
        with SessionLocal() as db:
            setting=db.get(GlobalSetting,DIRECTORY_KEY)
            value=(setting.value or {}) if setting else {}
            if number in value.get("excluded",[]) or any(r["phone"]==number and not r.get("active",True) for r in value.get("contacts",[])):
                return {"accepted":False,"reason":"contact_disabled"}
        authorized = number in _authorized_contacts()
        if not authorized and not stores:
            return {"accepted": False, "reason": "outside_scope"}
        if not data.is_photo and not data.text.strip():
            return {"accepted":False,"reason":"empty_message"}
        if data.photo_b64 and not data.is_photo:
            return {"accepted":False,"reason":"invalid_media"}
        now=time.time()
        photo=_normalize_photo(data.photo_b64) if data.is_photo else None
        body=data.text.strip()
        if data.is_photo:
            body=("📷 Fotografía recibida" if photo else "📷 Fotografía detectada · No se pudo recuperar la imagen") + ("\n"+body if body else "")
        if not _save_message({"id":data.provider_id,"direction":"inbound","recipient":number,"text":body,"status":"received","at":now},photo=photo):
            return {"accepted":True,"duplicate":True}
        with SessionLocal() as db:
            prior_thread=web_bot.thread(db,account,number)
            if prior_thread and prior_thread.conversation_id:
                prior_case=db.get(Conversation,prior_thread.conversation_id)
                prior_ticket=db.query(SupportTicket).filter_by(conversation_id=prior_thread.conversation_id).first()
                if (prior_ticket and prior_ticket.status=="closed") or (prior_case and prior_case.status=="closed" and not prior_ticket):
                    prior_thread.mode="closed"
                    prior_thread.pause_until=0
            thread=web_bot.register_inbound(db,account,number,now,admit=bool(stores and not authorized))
            mode=web_bot.effective_mode(thread,now)
            if thread.conversation_id:
                case=db.get(Conversation,thread.conversation_id)
                ticket=db.query(SupportTicket).filter_by(conversation_id=thread.conversation_id).first()
                if case and ticket and ticket.status!="closed" and (mode=="human" or case.status in ("bot_paused","human_active","help_pending")):
                    thread.mode="human"
                    thread.pause_until=0
                    mode="human"
                    # Persist actual inbound text/photos in the same case transcript.
                    key="web-case:"+hashlib.sha256((account+"|"+data.provider_id).encode()).hexdigest()
                    if not db.query(Message.id).filter_by(provider_message_id=key).first():
                        incoming=Message(conversation_id=case.id,direction="inbound",sender=number,body=body,
                            provider_message_id=key,raw_payload={"provider":"whatsapp_web","transport":"whatsapp_web","account":account,"recipient":number})
                        db.add(incoming)
                        db.flush()
                        if photo:
                            db.add(CaseAttachment(ticket_id=ticket.id,message_id=incoming.id,
                                filename="foto-whatsapp.jpg",content_type="image/jpeg",size_bytes=len(photo),
                                data=photo,source="whatsapp_web"))
                    case.updated_at=datetime.utcnow()
            db.commit()
        # A photograph is evidence, not a text answer to the decision tree.
        # Do not advance a menu or unlock human support on a photo-only message.
        if data.is_photo:
            return {"accepted":True,"bot_mode":mode,"photo_saved":bool(photo)}
        if not stores or mode!="auto" or len(_jobs)>=100:
            return {"accepted":True,"bot_mode":mode}
        try:
            with SessionLocal() as db:
                result=web_bot.run_tree(db,account,number,data.provider_id,data.text,stores,now)
                thread=web_bot.thread(db,account,number)
                if result.get("conversation_id"):
                    thread.conversation_id=result["conversation_id"]
                    conversation=db.get(Conversation,thread.conversation_id)
                    if conversation and conversation.status=="closed":
                        thread.mode="closed"
                if result.get("advisor_waiting"):
                    thread.mode="human"
                    thread.pause_until=0
                reply=str(result.get("reply_text") or "").strip()
                if not result.get("should_reply") or not reply:
                    db.commit()
                    return {"accepted":True,"bot_mode":mode}
                job_id=secrets.token_hex(16)
                row={"id":job_id,"direction":"outbound","recipient":number,"text":reply,"status":"queued","at":now,
                     "automatic":True,"advisor_ack":result.get("action")=="advisor_handoff","core_message_id":result.get("outbound_message_id")}
                db.add(WhatsAppPilotMessage(account=account,message_key=job_id,direction="outbound",recipient=number,text=reply,status="queued",at=now))
                db.commit()
                _jobs[job_id]=row
        except Exception:
            logging.getLogger(__name__).exception("WhatsApp Web chatbot processing failed")
        return {"accepted":True,"bot_mode":mode}

@router.post("/send")
def send(data: Outbound, _=Depends(require_super_admin)):
    _require_enabled()
    with _lock:
        if not _active() or _state["connection"] != "ready":
            raise HTTPException(409, "Worker no conectado")
        if data.account and _phone(data.account) != _state["bot"]:
            raise HTTPException(409, "La cuenta vinculada cambió; actualiza el panel")
        target = _phone(data.recipient) if data.recipient else _state["recipient"]
        if target not in _authorized_contacts():
            raise HTTPException(403, "Contacto fuera de la prueba")
        if not data.text.strip():
            raise HTTPException(422, "Mensaje vacío")
        if len(_jobs)>=100:
            raise HTTPException(429, "Cola de prueba llena")
        job_id = secrets.token_hex(16)
        row={"id": job_id, "direction":"outbound", "recipient":target, "text":data.text.strip(), "status":"queued", "at":time.time()}
        account=_state["bot"]
        with SessionLocal() as db:
            web_bot.manual_send(db,account,target,row["at"])
            db.add(WhatsAppPilotMessage(account=account,message_key=job_id,direction="outbound",recipient=target,text=row["text"],status="queued",at=row["at"]))
            db.commit()
        _jobs[job_id] = row
        return {"id":job_id, "status":"queued"}

@router.post("/worker/poll")
def poll(_=Depends(_worker)):
    with _lock:
        if not _active() or _state["connection"] != "ready":
            return {"job":None}
        allowed = _authorized_contacts()
        for row in list(_jobs.values()):
            if row["status"]=="queued" and (row["recipient"] not in allowed or
                    (row.get("actor_id") is not None and not _case_job_allowed(row)) or
                    (row.get("automatic") and not _bot_job_allowed(row))):
                _save_status(row, "unconfirmed")
                _jobs.pop(row["id"], None)
                continue
            if row["status"]=="queued":
                _save_status(row, "dispatching")
                return {"job":{"id":row["id"],"text":row["text"],"recipient":row["recipient"]}}
        return {"job":None}

@router.post("/worker/result")
def result(data: Result, _=Depends(_worker)):
    with _lock:
        row=_jobs.get(data.job_id)
        if not row or row["status"]!="dispatching":
            raise HTTPException(409, "Envío desconocido o ya procesado")
        _save_status(row, "accepted_by_client" if data.accepted and data.provider_id else "unconfirmed")
        _jobs.pop(data.job_id)
        return {"status":row["status"]}


# The linked device is a single shared inbox. Granting access never changes the
# existing core company permissions, and no scoped user may see a wider inbox.
WORKSPACE_ACCESS_KEY = "wa_workspace_user_access_v1"

def _workspace_scope_ok(db, user):
    allowed = allowed_company_ids(db,user)
    if allowed is None:
        return True
    companies = {r[0] for r in db.query(Company.id).all()}
    return bool(companies and companies.issubset(allowed))

def _workspace_mode(db, user):
    if not user or not user.is_active:
        return "off"
    if user.username=="admin" and user.role=="admin":
        return "admin"
    if not _workspace_scope_ok(db,user):
        return "off"
    setting=db.get(GlobalSetting,WORKSPACE_ACCESS_KEY)
    grant=(setting.value or {}).get("users",{}).get(str(user.id),{}) if setting else {}
    if grant.get("username") != user.username:
        return "off"
    mode=grant.get("mode","off")
    if mode=="send" and user.role=="lector":return "read"
    return mode if mode in ("read","send") else "off"

def _workspace_mode_by_id(user_id):
    with SessionLocal() as db:
        return _workspace_mode(db,db.get(User,user_id))

def _workspace_require(user, sending=False):
    mode=_workspace_mode_by_id(user.id)
    if mode=="off" or (sending and mode not in ("admin","send")):
        raise HTTPException(403,"No tienes autorización para esta operación de WhatsApp")
    return mode

class WorkspaceGrant(BaseModel):
    mode: str

@router.get("/workspace/access")
def workspace_access(user: User=Depends(get_current_user)):
    with _lock:
        mode=_workspace_mode_by_id(user.id)
        return {"mode":mode,"enabled":mode!="off","account":_account() if mode in ("admin","send") else "", "connected":bool(mode in ("admin","send") and _active() and whatsapp_central.exit_code() is None and _state["connection"]=="ready")}

@router.get("/workspace/users")
def workspace_users(_=Depends(require_super_admin)):
    with _lock, SessionLocal() as db:
        setting=db.get(GlobalSetting,WORKSPACE_ACCESS_KEY)
        grants=(setting.value or {}).get("users",{}) if setting else {}
        users=db.query(User).filter(User.username!="admin").order_by(User.username).all()
        return {"users":[{"id":u.id,"username":u.username,"role":u.role,"active":u.is_active,
                          "scope_ok":_workspace_scope_ok(db,u),"mode":_workspace_mode(db,u),
                          "configured_mode":grants.get(str(u.id),{}).get("mode","off")
                          if grants.get(str(u.id),{}).get("username")==u.username else "off"} for u in users]}

@router.put("/workspace/users/{user_id}")
def workspace_grant(user_id: int,data: WorkspaceGrant,_=Depends(require_super_admin)):
    if data.mode not in ("off","read","send"):
        raise HTTPException(422,"Permiso inválido")
    with _lock, SessionLocal() as db:
        user=db.get(User,user_id)
        if not user or user.username=="admin":
            raise HTTPException(404,"Usuario no encontrado")
        if data.mode=="send" and user.role=="lector":
            raise HTTPException(422,"El rol lector no puede enviar mensajes")
        if data.mode!="off" and (not user.is_active or not _workspace_scope_ok(db,user)):
            raise HTTPException(409,"La bandeja es compartida; el usuario requiere acceso a todas las empresas y estar activo")
        setting=db.get(GlobalSetting,WORKSPACE_ACCESS_KEY)
        if setting is None:
            setting=GlobalSetting(key=WORKSPACE_ACCESS_KEY)
            db.add(setting)
        value=dict(setting.value or {})
        grants=dict(value.get("users",{}))
        if data.mode=="off":
            grants.pop(str(user_id),None)
        else:
            grants[str(user_id)]={"username":user.username,"mode":data.mode,"updated_at":time.time()}
        value["users"]=grants
        setting.value=value
        db.commit()
    return {"mode":data.mode}

# UI 184: operation metadata is separate from messages and ticket records.
# All writes use the existing workspace authorization and account namespace.
def _case_key(account,recipient):
    return "wa_ops_v1:"+account+":"+recipient

def _case_record(db,account,recipient):
    row=db.get(GlobalSetting,_case_key(account,recipient))
    return row,dict(row.value or {}) if row else {}

def _case_owner(db,record):
    owner=db.get(User,record.get("owner_id")) if record.get("owner_id") else None
    if not owner or not owner.is_active or owner.username!=record.get("owner_name"):
        return None
    if _workspace_mode(db,owner) in ("admin","send"):
        return owner
    case=db.get(Conversation,record.get("case_conversation_id")) if record.get("case_conversation_id") else None
    ticket=db.query(SupportTicket).filter_by(conversation_id=case.id).first() if case else None
    if case and ticket and ticket.status!="closed" and has_permission(db,owner,"reply_conversations") and can_access_company(db,owner,case.company_id):
        return owner
    return None

def _case_view(db,account,recipient,user_id):
    _,record=_case_record(db,account,recipient)
    owner=_case_owner(db,record)
    thread=web_bot.thread(db,account,recipient)
    conversation=db.get(Conversation,thread.conversation_id) if thread and thread.conversation_id else None
    company=db.get(Company,conversation.company_id) if conversation and conversation.company_id else None
    channel=db.query(ConversationChannel).filter_by(conversation_id=conversation.id).first() if conversation else None
    store=db.get(Store,channel.store_id) if channel and channel.store_id else None
    ticket=db.query(SupportTicket).filter_by(conversation_id=conversation.id).first() if conversation else None
    from ..services.ticketing import ticket_code
    return {"owner_id":owner.id if owner else None,"owner_name":owner.username if owner else "",
            "owned_by_me":bool(owner and owner.id==user_id),
            "priority":record.get("priority","normal"),"assigned_at":record.get("assigned_at",0) if owner else 0,
            "company_name":company.name if company else "", "store_name":store.name if store else "",
            "ticket_code":ticket_code(ticket,company,store) if ticket else "",
            "ticket_id":ticket.id if ticket else None}

def _check_case_owner(db,account,recipient,user,require_claim=False):
    _,record=_case_record(db,account,recipient)
    owner=_case_owner(db,record)
    if owner and owner.id!=user.id:
        raise HTTPException(409,"La conversación está asignada a "+owner.username+". Solicita su transferencia.")
    if require_claim and not owner:
        thread=web_bot.thread(db,account,recipient)
        if thread and thread.mode=="human":
            raise HTTPException(409,"Toma la conversación antes de responder.")

class CaseUpdate(BaseModel):
    account: str
    recipient: str
    action: str
    owner_id: int | None = None
    text: str = Field(default="",max_length=1000)
    priority: str = "normal"

@router.get("/workspace/case")
def workspace_case(account:str,recipient:str,user:User=Depends(get_current_user)):
    with _lock:
        mode=_workspace_require(user)
        number=_phone(recipient)
        if account!=_account() or not re.fullmatch(r"52[0-9]{10}",number) or number==account:
            raise HTTPException(409,"La cuenta o el contacto cambió")
        with SessionLocal() as db:
            thread=web_bot.thread(db,account,number)
            if not thread and not db.query(WhatsAppPilotMessage.id).filter_by(account=account,recipient=number).first():
                raise HTTPException(404,"Conversación inexistente")
            _,record=_case_record(db,account,number)
            choices=[{"id":u.id,"name":u.username} for u in db.query(User).filter_by(is_active=True).order_by(User.username).all() if _workspace_mode(db,u) in ("admin","send")] if mode=="admin" else []
            return {**_case_view(db,account,number,user.id),"notes":record.get("notes",[]),"assignees":choices}

@router.put("/workspace/case")
def update_workspace_case(data:CaseUpdate,user:User=Depends(get_current_user)):
    with _lock:
        mode=_workspace_require(user,sending=True)
        account=_account()
        number=_phone(data.recipient)
        if data.account!=account or number==account or not re.fullmatch(r"52[0-9]{10}",number):
            raise HTTPException(409,"La cuenta o el contacto cambió")
        with SessionLocal() as db:
            thread=web_bot.thread(db,account,number)
            if not thread:
                raise HTTPException(404,"Conversación inexistente")
            row,record=_case_record(db,account,number)
            owner=_case_owner(db,record)
            if data.action=="claim":
                if thread.mode!="human":
                    raise HTTPException(409,"Solo puedes tomar solicitudes de asesor. Usa la pausa para otros chats.")
                if owner and owner.id!=user.id:
                    raise HTTPException(409,"Ya está atendiendo "+owner.username)
                target=db.get(User,user.id)
                record.update(owner_id=target.id,owner_name=target.username,assigned_at=time.time())
            elif data.action=="assign":
                if mode!="admin":
                    raise HTTPException(403,"Solo el administrador puede reasignar")
                if thread.mode!="human":
                    raise HTTPException(409,"Solo se asignan solicitudes de asesor")
                target=db.get(User,data.owner_id) if data.owner_id else None
                if not target or _workspace_mode(db,target) not in ("admin","send"):
                    raise HTTPException(422,"Selecciona un asesor autorizado")
                record.update(owner_id=target.id,owner_name=target.username,assigned_at=time.time())
            elif data.action=="note":
                _check_case_owner(db,account,number,user)
                text=data.text.strip()
                if not text: raise HTTPException(422,"Escribe una nota")
                notes=list(record.get("notes",[]))
                if len(notes)>=200: raise HTTPException(409,"Límite de notas internas alcanzado")
                notes.append({"author":user.username,"text":text,"at":time.time()})
                record["notes"]=notes
            elif data.action=="priority":
                _check_case_owner(db,account,number,user)
                if data.priority not in ("normal","alta","critica"):
                    raise HTTPException(422,"Prioridad inválida")
                record["priority"]=data.priority
            else:
                raise HTTPException(422,"Acción inválida")
            if data.action in ("claim","assign") and thread.conversation_id:
                for request in db.query(HelpRequest).filter_by(conversation_id=thread.conversation_id,status="new").all():
                    request.status="reviewing"
            if row is None:
                row=GlobalSetting(key=_case_key(account,number))
                db.add(row)
            row.value=record
            row.updated_by=user.username
            db.commit()
            return _case_view(db,account,number,user.id)

def _workspace_case_snapshot(snapshot,user):
    account=snapshot.get("account","")
    contacts=snapshot.get("contacts",[])
    if not account or not contacts:return snapshot
    # Bulk-load metadata, rather than making a query per contact every refresh.
    numbers=[c["phone"] for c in contacts]
    keys=[_case_key(account,n) for n in numbers]
    with SessionLocal() as db:
        records={r.key:dict(r.value or {}) for r in db.query(GlobalSetting).filter(GlobalSetting.key.in_(keys)).all()}
        threads={r.recipient:r for r in db.query(WhatsAppWebThread).filter_by(account=account).all()}
        ids={r.conversation_id for r in threads.values() if r.conversation_id}
        conversations={r.id:r for r in db.query(Conversation).filter(Conversation.id.in_(ids)).all()} if ids else {}
        channels={r.conversation_id:r for r in db.query(ConversationChannel).filter(ConversationChannel.conversation_id.in_(ids)).all()} if ids else {}
        tickets={r.conversation_id:r for r in db.query(SupportTicket).options(selectinload(SupportTicket.public_reference)).filter(SupportTicket.conversation_id.in_(ids)).all()} if ids else {}
        company_ids={r.company_id for r in conversations.values() if r.company_id}
        store_ids={r.store_id for r in channels.values() if r.store_id}
        companies={r.id:r for r in db.query(Company).filter(Company.id.in_(company_ids)).all()} if company_ids else {}
        stores={r.id:r for r in db.query(Store).filter(Store.id.in_(store_ids)).all()} if store_ids else {}
        owner_cache={}
        from ..services.ticketing import ticket_code
        for c in contacts:
            number=c["phone"]
            record=records.get(_case_key(account,number),{})
            owner_key=(record.get("owner_id"),record.get("owner_name"))
            if owner_key not in owner_cache:
                owner_cache[owner_key]=_case_owner(db,record)
            owner=owner_cache[owner_key]
            thread=threads.get(number)
            cid=thread.conversation_id if thread else None
            conversation=conversations.get(cid)
            channel=channels.get(cid)
            company=companies.get(conversation.company_id) if conversation else None
            store=stores.get(channel.store_id) if channel else None
            ticket=tickets.get(cid)
            c.update(owner_id=owner.id if owner else None,owner_name=owner.username if owner else "",
                owned_by_me=bool(owner and owner.id==user.id),priority=record.get("priority","normal"),
                assigned_at=record.get("assigned_at",0) if owner else 0,
                company_name=company.name if company else "",store_name=store.name if store else "",
                ticket_code=ticket_code(ticket,company,store) if ticket else "",ticket_id=ticket.id if ticket else None)
            if owner and owner.id!=user.id:c["can_send"]=False
    return snapshot

@router.get("/workspace/status")
def workspace_status(user: User=Depends(require_super_admin)):
    with _lock:
        mode=_workspace_require(user)
        snapshot=_workspace_case_snapshot(status(None),user)
        if mode=="admin":
            return {**snapshot,"access_mode":mode}
        # Explicit whitelist; never disclose QR, approval token or admin diagnostics.
        return {"access_mode":mode,"enabled":snapshot.get("enabled",False),
                "connected":snapshot.get("connected",False),"connection":"ready" if snapshot.get("connected") else "offline",
                "account":snapshot.get("account",""),"automatic_replies":snapshot.get("automatic_replies",False),"messages":snapshot.get("messages",[]),
                "contacts":[{**c,"can_send":bool(mode=="send" and c.get("can_send"))} for c in snapshot.get("contacts",[])]}


def _restricted_overview(user):
    """Operational data is independent of shared inbox access; never return phone numbers here."""
    with SessionLocal() as db:
        allowed=allowed_company_ids(db,user)
        perms=permissions_for_user(db,user)
        def scope(query,column):
            return query if allowed is None else query.filter(column.in_(allowed))
        ticket_visible=any(perms.get(k) for k in ("view_conversations","view_reports","close_cases"))
        counts=scope(db.query(Company.name,func.count(SupportTicket.id)).join(
            SupportTicket,SupportTicket.company_id==Company.id
        ).filter(SupportTicket.status!="closed"),SupportTicket.company_id).group_by(Company.name).all() if ticket_visible else []
        requests=scope(db.query(HelpRequest).filter(HelpRequest.status=="new"),HelpRequest.company_id) if perms.get("view_requests") else None
        waiting=requests.count() if requests is not None else None
        rows=[]
        if requests is not None:
            for row in requests.order_by(HelpRequest.created_at.asc()).limit(50).all():
                company=db.get(Company,row.company_id) if row.company_id else None
                ticket=scope(db.query(SupportTicket).filter_by(conversation_id=row.conversation_id),SupportTicket.company_id).first() if row.conversation_id and ticket_visible else None
                store=db.get(Store,ticket.store_id) if ticket and ticket.store_id else None
                from ..services.ticketing import ticket_code
                rows.append({"help_id":row.id,"conversation_id":row.conversation_id,
                    "company":company.name if company else "Sin marca","store":store.name if store else "Por identificar",
                    "ticket":ticket_code(ticket,company,store) if ticket and ticket_visible else "",
                    "issue":str(row.body or "Solicitud de asesor")[:240],
                    "at":row.created_at.replace(tzinfo=timezone.utc).timestamp() if row.created_at else 0})
        conv=scope(db.query(Conversation),Conversation.company_id)
        human=conv.filter(Conversation.status=="human_active").count() if perms.get("view_conversations") else None
        auto=conv.filter(Conversation.status=="open").count() if perms.get("view_conversations") else None
        account=_account()
        config=web_bot.config(db,account)
        bot_enabled=bool(web_bot.selected_stores(db,account)) if allowed is None else bool(config["enabled"] and set(config["company_ids"]).intersection(allowed))
        return {"connected":bool(_active() and whatsapp_central.exit_code() is None and _state["connection"]=="ready"),
            "bot_enabled":bot_enabled,"waiting":waiting,"human":human,"auto":auto,
            "tickets":sum(n for _,n in counts) if ticket_visible else None,
            "distribution":[{"company":name,"count":n} for name,n in sorted(counts)],
            "pending":rows,"workspace_access":False,"summary_source":"core"}

@router.get("/workspace/overview")
def workspace_overview(user: User=Depends(get_current_user)):
    """Operational overview available independently of inbox access."""
    with _lock:
        if _workspace_mode_by_id(user.id)!="admin":
            return _restricted_overview(user)
        snapshot=_workspace_case_snapshot(status(None),user)
        contacts=snapshot.get("contacts",[])
        pending=[c for c in contacts if c.get("bot_mode")=="human" and not c.get("owner_id")]
        latest={m["recipient"]:m for m in snapshot.get("messages",[])}
        with SessionLocal() as db:
            counts=db.query(Company.name,func.count(SupportTicket.id)).join(
                SupportTicket,SupportTicket.company_id==Company.id
            ).filter(SupportTicket.status!="closed").group_by(Company.name).all()
            ids=[c["ticket_id"] for c in pending if c.get("ticket_id")]
            tickets={t.id:t for t in db.query(SupportTicket).filter(SupportTicket.id.in_(ids)).all()} if ids else {}
            rows=[]
            for c in pending:
                ticket=tickets.get(c.get("ticket_id"))
                last=latest.get(c["phone"],{})
                description=ticket.description if ticket else ""
                # Prefer the issue in the saved intake, not the final bot acknowledgement.
                if description and "Situación:" in description:
                    description=description.split("Situación:",1)[1].strip()
                timestamp=ticket.opened_at.replace(tzinfo=timezone.utc).timestamp() if ticket and ticket.opened_at else last.get("at",0)
                rows.append({"recipient":c["phone"],"name":c.get("name",""),
                    "company":c.get("company_name") or c.get("company") or "Sin marca",
                    "store":c.get("store_name") or c.get("store") or "Por identificar",
                    "ticket":c.get("ticket_code") or "", "issue":str(description or "Solicitud de asesor")[:240],
                    "at":timestamp,"priority":c.get("priority","normal")})
            rows.sort(key=lambda c:({"critica":0,"alta":1}.get(c["priority"],2),c["at"]))
            return {"connected":bool(snapshot.get("connected")),"bot_enabled":bool(snapshot.get("automatic_replies")),
                "waiting":len(pending),"human":sum(c.get("bot_mode")=="human" and bool(c.get("owner_id")) for c in contacts),
                "auto":sum(c.get("bot_mode")=="auto" for c in contacts) if snapshot.get("automatic_replies") else 0,
                "tickets":sum(n for _,n in counts),"distribution":[{"company":name,"count":n} for name,n in sorted(counts)],
                "pending":rows[:50],"workspace_access":True,"summary_source":"whatsapp_web"}

@router.get("/workspace/photo/{cursor}")
def workspace_photo(cursor:int,account:str,recipient:str,user:User=Depends(require_super_admin)):
    _require_enabled()
    with _lock:
        _workspace_require(user)
        number=_phone(recipient)
        if account!=_account() or not re.fullmatch(r"52[0-9]{10}",number):
            raise HTTPException(404,"Fotografía no encontrada")
        with SessionLocal() as db:
            row=db.query(WhatsAppWebPhoto).join(WhatsAppPilotMessage,
                WhatsAppPilotMessage.id==WhatsAppWebPhoto.message_id).filter(
                WhatsAppWebPhoto.message_id==cursor,WhatsAppPilotMessage.account==account,
                WhatsAppPilotMessage.recipient==number).first()
            if not row:
                raise HTTPException(404,"Fotografía no encontrada")
            return Response(row.data,media_type=row.content_type,headers={
                "Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff",
                "Content-Disposition":'inline; filename="foto.jpg"'})

@router.get("/workspace/history")
def workspace_history(recipient: str,before: int=0,user: User=Depends(require_super_admin)):
    with _lock:
        _workspace_require(user)
        return history(recipient,before,None)

@router.get("/workspace/directory")
def workspace_directory(user: User=Depends(get_current_user)):
    with _lock:
        _workspace_require(user,sending=True)
        return directory(None)

@router.post("/workspace/contact")
def workspace_create_contact(data: DirectoryContact,user: User=Depends(get_current_user)):
    with _lock:
        _workspace_require(user,sending=True)
        return create_directory_contact(data,None)

class OpenDirectoryContact(BaseModel):
    contact_id: int

@router.post("/workspace/enroll")
def workspace_enroll(data: OpenDirectoryContact,user: User=Depends(get_current_user)):
    with _lock:
        _workspace_require(user,sending=True)
        return _open_directory_contact(data.contact_id)

@router.post("/workspace/send")
def workspace_send(data: Outbound,user: User=Depends(get_current_user)):
    with _lock:
        mode=_workspace_require(user,sending=True)
        with SessionLocal() as db:
            _check_case_owner(db,_account(),_phone(data.recipient) if data.recipient else _state["recipient"],user,require_claim=True)
        response=send(data,None)
        _jobs[response["id"]]["actor_id"]=user.id
        return response


def _case_job_allowed(row):
    with SessionLocal() as db:
        user=db.get(User,row["actor_id"])
        if row.get("unified_case_id"):
            case=db.get(Conversation,row["unified_case_id"])
            ticket=db.query(SupportTicket).filter_by(conversation_id=case.id).first() if case else None
            thread=web_bot.thread(db,_state["bot"],row["recipient"])
            if not user or not user.is_active or not case or not ticket or ticket.status=="closed" or not thread or thread.conversation_id!=case.id:
                return False
            if not has_permission(db,user,"reply_conversations") or not can_access_company(db,user,case.company_id):
                return False
        elif _workspace_mode(db,user) not in ("admin","send"):return False
        try:
            _check_case_owner(db,_state["bot"],row["recipient"],user,require_claim=True)
        except HTTPException:
            return False
        return True

def _bot_job_allowed(row):
    account=_state["bot"]
    with SessionLocal() as db:
        thread=web_bot.thread(db,account,row["recipient"])
        return bool(web_bot.selected_stores(db,account) and thread and
                    (web_bot.effective_mode(thread,time.time()) in ("auto","closed") or
                     (thread.mode=="human" and row.get("advisor_ack") is True)))

class WebBotConfig(BaseModel):
    account: str = Field(min_length=10,max_length=32)
    enabled: bool
    company_ids: list[int] = Field(default_factory=list,max_length=200)

class WebBotMode(BaseModel):
    account: str
    recipient: str
    mode: str

@router.get("/bot/config")
def bot_config(_=Depends(require_super_admin)):
    with _lock:
        account=_account()
        with SessionLocal() as db:
            value=web_bot.config(db,account)
            companies=db.query(Company).filter(Company.is_active.is_(True)).order_by(Company.name).all()
            return {**value,"account":account,"companies":[{"id":c.id,"name":c.name} for c in companies]}

@router.put("/bot/config")
def set_bot_config(data:WebBotConfig,_=Depends(require_super_admin)):
    _require_enabled()
    with _lock:
        account=_account()
        if not account or data.account!=account or not _state["bot"] or account!=_state["bot"] or not _active():
            raise HTTPException(409,"Vincula y autoriza la cuenta antes de configurar el chatbot")
        with SessionLocal() as db:
            ids=sorted(set(data.company_ids))
            valid={r[0] for r in db.query(Company.id).filter(Company.id.in_(ids),Company.is_active.is_(True)).all()}
            if set(ids)!=valid or (data.enabled and not ids):
                raise HTTPException(422,"Selecciona empresas activas")
            key=web_bot.config_key(account)
            setting=db.get(GlobalSetting,key)
            if setting is None:
                setting=GlobalSetting(key=key)
                db.add(setting)
            setting.value={"enabled":data.enabled,"company_ids":ids}
            db.commit()
        for job_id,row in list(_jobs.items()):
            if row.get("automatic") and row["status"]=="queued":
                _save_status(row,"unconfirmed")
                _jobs.pop(job_id,None)
    return bot_config(None)

@router.put("/workspace/bot-mode")
def set_bot_mode(data:WebBotMode,user:User=Depends(get_current_user)):
    _require_enabled()
    with _lock:
        _workspace_require(user,sending=True)
        account=_account()
        number=_phone(data.recipient)
        if data.account!=account or not re.fullmatch(r"52[0-9]{10}",number) or number==account:
            raise HTTPException(409,"La cuenta o el contacto cambió")
        if data.mode not in ("auto","timed","closed"):
            raise HTTPException(422,"Modo inválido")
        with SessionLocal() as db:
            thread=web_bot.thread(db,account,number)
            if not thread:
                existing=db.query(WhatsAppPilotMessage).filter_by(account=account,recipient=number).first()
                if not existing:
                    raise HTTPException(404,"Conversación inexistente")
                thread=web_bot.new_thread(db,account,number,origin="outbound",now=time.time())
            _check_case_owner(db,account,number,user)
            if data.mode in ("auto","closed"):
                record_row,record=_case_record(db,account,number)
                if record_row:
                    record_row.value={**record,"owner_id":None,"owner_name":"","assigned_at":0}
            if thread.mode=="human" and data.mode=="timed":
                raise HTTPException(409,"La atención humana permanece bloqueada hasta activar el chatbot o finalizar la conversación")
            if data.mode=="closed":
                web_bot.finish(db,thread)
            else:
                if data.mode=="auto" and thread.mode=="human" and thread.conversation_id:
                    conversation=db.get(Conversation,thread.conversation_id)
                    if conversation:
                        # Resume only by an explicit authorized user action.
                        conversation.status="closed"
                        conversation.state="fin"
                    thread.conversation_id=None
                thread.mode=data.mode
                thread.pause_until=time.time()+web_bot.PAUSE_SECONDS if data.mode=="timed" else 0
                thread.updated_at=time.time()
            db.commit()
            response=web_bot.view(thread,time.time())
        if data.mode!="auto":
            for job_id,row in list(_jobs.items()):
                if row.get("automatic") and row["recipient"]==number and row["status"]=="queued":
                    _save_status(row,"unconfirmed")
                    _jobs.pop(job_id,None)
        return response


def send_unified_case(conversation_id, text, user_id):
    """Reply via the approved Web account only for the exact linked active case."""
    _require_enabled()
    text=str(text or "").strip()
    if not text or len(text)>4000:
        raise HTTPException(422,"Escribe un mensaje de 1 a 4000 caracteres")
    with _lock:
        if not _active() or _state["connection"]!="ready" or whatsapp_central.exit_code() is not None:
            raise HTTPException(409,"WhatsApp Web desconectado. No se envió el mensaje.")
        account=_state["bot"]
        if len(_jobs)>=100:
            raise HTTPException(429,"Cola de WhatsApp llena")
        allowed=_authorized_contacts()
        with SessionLocal() as db:
            user=db.get(User,user_id)
            case=db.query(Conversation).filter_by(id=conversation_id).with_for_update().first()
            if not user or not user.is_active or not case or not has_permission(db,user,"reply_conversations") or not can_access_company(db,user,case.company_id):
                raise HTTPException(403,"No tienes permiso para atender este caso")
            ticket=db.query(SupportTicket).filter_by(conversation_id=case.id).first()
            if not ticket or ticket.status=="closed":
                raise HTTPException(409,"El ticket ya está cerrado")
            channel=db.query(ConversationChannel).filter_by(conversation_id=case.id).first()
            thread=db.query(WhatsAppWebThread).filter_by(account=account,conversation_id=case.id).first()
            if not channel or channel.phone_number_id!="web:"+account or not thread or thread.recipient not in allowed:
                raise HTTPException(409,"No existe una ruta Web autorizada para este expediente")
            target=thread.recipient
            _check_case_owner(db,account,target,user)
            record_row,record=_case_record(db,account,target)
            if record_row is None:
                record_row=GlobalSetting(key=_case_key(account,target))
                db.add(record_row)
            record.update(owner_id=user.id,owner_name=user.username,assigned_at=record.get("assigned_at") or time.time(),case_conversation_id=case.id)
            record_row.value=record
            record_row.updated_by=user.username
            thread.mode="human"
            thread.pause_until=0
            thread.updated_at=time.time()
            case.status="bot_paused"
            case.updated_at=datetime.utcnow()
            for request in db.query(HelpRequest).filter_by(conversation_id=case.id,status="new").all():
                request.status="reviewing"
            job_id=secrets.token_hex(16)
            message=Message(conversation_id=case.id,direction="outbound",sender=user.username,body=text,
                raw_payload={"manual":True,"transport":"whatsapp_web","delivery_status":"queued","web_job_id":job_id,"account":account})
            db.add(message)
            db.flush()
            row={"id":job_id,"direction":"outbound","recipient":target,"text":text,"status":"queued","at":time.time(),
                "actor_id":user.id,"core_message_id":message.id,"unified_case_id":case.id}
            db.add(WhatsAppPilotMessage(account=account,message_key=job_id,direction="outbound",recipient=target,text=text,status="queued",at=row["at"]))
            db.add(AuditLog(username=user.username,action="unified_web_reply_queued",entity="conversation",entity_id=str(case.id),details={"message_id":message.id}))
            mid=message.id
            db.commit()
        _jobs[job_id]=row
        return {"status":"queued","queued":True,"sent":False,"message_id":mid,"transport":"whatsapp_web","chatbot_paused":True}
