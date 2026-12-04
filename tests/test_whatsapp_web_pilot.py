import pytest
from fastapi import HTTPException
from app.routers import whatsapp_web_pilot as p
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.models import WhatsAppPilotMessage

@pytest.fixture(autouse=True)
def isolated_history(monkeypatch):
    engine = create_engine('sqlite:///:memory:')
    WhatsAppPilotMessage.__table__.create(engine)
    monkeypatch.setattr(p, 'SessionLocal', sessionmaker(bind=engine))
    monkeypatch.setattr(p, '_directory', lambda: [])
    yield
    engine.dispose()

def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("PHYGITAL_WEB_TEST_ENABLED", raising=False)
    assert not p.status(None)["enabled"]
    with pytest.raises(HTTPException):
        p.start(None)

def test_self_recipient_blocked(monkeypatch):
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000000")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    assert not p._configured()

def test_pilot_requires_connected_worker(monkeypatch):
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000001")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    monkeypatch.setattr(p.whatsapp_central,'available',lambda: True)
    monkeypatch.setattr(p.whatsapp_central,'launch',lambda key: None)
    p.start(None)
    try:
        with pytest.raises(HTTPException) as exc:
            p.send(p.Outbound(text="test"),None)
        assert exc.value.status_code==409
    finally:
        p.stop(None)


def test_excel_directory_validates_and_normalizes(monkeypatch):
    from io import BytesIO
    from openpyxl import Workbook
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    wb = Workbook()
    ws = wb.active
    ws.append(["Número","Tienda","Puesto","Nombre","Notas"])
    ws.append(["+52 55 5000 0002","Tienda A","Supervisor","Prueba A","Nota"])
    output = BytesIO()
    wb.save(output)
    assert p._parse_directory(output.getvalue()) == [
        {"phone":"525550000002","store":"Tienda A","position":"Supervisor","name":"Prueba A","notes":"Nota"}]
    ws.append(["5550000002","Tienda B","Puesto","Prueba B",""])
    output = BytesIO()
    wb.save(output)
    with pytest.raises(ValueError, match="duplicado"):
        p._parse_directory(output.getvalue())

def test_individual_enrollment_and_message_isolation(monkeypatch):
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000001")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    monkeypatch.setattr(p.whatsapp_central,'available',lambda: True)
    monkeypatch.setattr(p.whatsapp_central,'launch',lambda key: None)
    second = {"id":42,"phone":"525550000002","name":"Prueba B"}
    monkeypatch.setattr(p,'_directory',lambda:[second])
    p.start(None)
    try:
        p.worker_status(p.WorkerStatus(connection="ready",account="525550000000"),None)
        with pytest.raises(HTTPException) as exc:
            p.send(p.Outbound(text="test",recipient=second["phone"]),None)
        assert exc.value.status_code==403
        with pytest.raises(HTTPException) as exc:
            p.enroll(p.Enroll(contact_id=42),None)
        assert exc.value.status_code==422
        p.enroll(p.Enroll(contact_id=42,consent_confirmed=True),None)
        job = p.send(p.Outbound(text="test",recipient=second["phone"]),None)
        assert p.poll(None)["job"]["recipient"]==second["phone"]
        p.result(p.Result(job_id=job["id"],accepted=True,provider_id="out"),None)
        p.inbound(p.Inbound(provider_id="in",sender=second["phone"],text="reply"),None)
        assert [m["recipient"] for m in p.history(second["phone"],0,None)["messages"]]==[second["phone"],second["phone"]]
        p.inbound(p.Inbound(provider_id="in",sender=second["phone"],text="reply"),None)
        assert len(p.history(second["phone"],0,None)["messages"])==2
        pending = p.send(p.Outbound(text="pending",recipient=second["phone"]),None)
        p.stop(None)
        archived = p.history(second["phone"],0,None)["messages"]
        assert len(archived)==3 and archived[-1]["status"]=="unconfirmed"
        assert any(c["phone"]==second["phone"] and not c["can_send"] for c in p.status(None)["contacts"])
        p.start(None)
        p.worker_status(p.WorkerStatus(connection="ready",account="525550000000"),None)
        assert p.poll(None)["job"] is None
        monkeypatch.setattr(p,'_directory',lambda:[])
        with pytest.raises(HTTPException) as exc:
            p.send(p.Outbound(text="test",recipient=second["phone"]),None)
        assert exc.value.status_code==403
    finally:
        p.stop(None)
