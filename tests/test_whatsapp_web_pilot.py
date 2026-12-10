import pytest
from fastapi import HTTPException
from app.routers import whatsapp_web_pilot as p
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.models import WhatsAppWebPhoto, Conversation, ConversationChannel, SupportTicket, SupportTicketReference, HelpRequest, WhatsAppPilotMessage, WhatsAppPilotAccount, WhatsAppPilotAlert, Contact, GlobalSetting, User, UserPermission, UserCompanyAccess, Company, Store, WhatsAppWebThread

actual_directory = p._directory

@pytest.fixture(autouse=True)
def isolated_history(monkeypatch):
    engine = create_engine('sqlite:///:memory:')
    WhatsAppPilotMessage.__table__.create(engine)
    WhatsAppWebPhoto.__table__.create(engine)
    WhatsAppPilotAccount.__table__.create(engine)
    WhatsAppPilotAlert.__table__.create(engine)
    WhatsAppWebThread.__table__.create(engine)
    Contact.__table__.create(engine)
    User.__table__.create(engine)
    Company.__table__.create(engine)
    Store.__table__.create(engine)
    UserPermission.__table__.create(engine)
    UserCompanyAccess.__table__.create(engine)
    GlobalSetting.__table__.create(engine)
    Conversation.__table__.create(engine)
    ConversationChannel.__table__.create(engine)
    SupportTicket.__table__.create(engine)
    SupportTicketReference.__table__.create(engine)
    HelpRequest.__table__.create(engine)
    monkeypatch.setattr(p, 'SessionLocal', sessionmaker(bind=engine))
    monkeypatch.setattr(p, '_directory', lambda: [])
    yield
    engine.dispose()

def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("PHYGITAL_WEB_TEST_ENABLED", raising=False)
    assert not p.status(None)["enabled"]
    with pytest.raises(HTTPException):
        p.start(None)

def test_self_recipient_blocked_at_approval(monkeypatch):
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000000")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    monkeypatch.setattr(p.whatsapp_central,'available',lambda: True)
    monkeypatch.setattr(p.whatsapp_central,'launch',lambda key: None)
    p.start(None)
    try:
        p.worker_status(p.WorkerStatus(connection="ready",account="525550000000"),None)
        with pytest.raises(HTTPException) as exc:
            p.approve_link(p.LinkApproval(account="525550000000",approval_id=p.status(None)["approval_id"]),None)
        assert exc.value.status_code==422
    finally:
        p.stop(None)

def confirm_account(number):
    first = p.worker_status(p.WorkerStatus(connection="ready",account=number),None)
    assert first["approved"] is False and first["recipients"]==[]
    pending=p.status(None)
    assert pending["connection"]=="approval_pending" and not pending["connected"]
    with pytest.raises(HTTPException) as exc:
        p.send(p.Outbound(text="blocked"),None)
    assert exc.value.status_code==409
    assert p.poll(None)["job"] is None
    with pytest.raises(HTTPException):
        p.approve_link(p.LinkApproval(account="5550000099",approval_id=pending["approval_id"]),None)
    with pytest.raises(HTTPException):
        p.approve_link(p.LinkApproval(account=number,approval_id="incorrect"),None)
    p.approve_link(p.LinkApproval(account=number,approval_id=pending["approval_id"]),None)
    assert not p.status(None)["connected"]
    ready=p.worker_status(p.WorkerStatus(connection="ready",account=number),None)
    assert ready["approved"] is True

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
        confirm_account("525550000000")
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
        confirm_account("525550000000")
        assert p.poll(None)["job"] is None
        monkeypatch.setattr(p,'_directory',lambda:[])
        with pytest.raises(HTTPException) as exc:
            p.send(p.Outbound(text="test",recipient=second["phone"]),None)
        assert exc.value.status_code==403
    finally:
        p.stop(None)


def test_manual_directory_create_edit_disable_export(monkeypatch):
    from io import BytesIO
    from openpyxl import load_workbook
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000001")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    monkeypatch.setattr(p,'_directory',actual_directory)
    data=p.DirectoryContact(phone="5550000003",name="Prueba C",store="Tienda C",position="Gerente",company="Empresa C",notes="=1+1")
    contact=p.create_directory_contact(data,None)["contact"]
    assert contact["phone"]=="525550000003" and contact["active"]
    with pytest.raises(HTTPException) as exc:
        p.create_directory_contact(data,None)
    assert exc.value.status_code==409
    changed=data.model_copy(update={"name":"Prueba editada"})
    assert p.edit_directory_contact(contact["phone"],changed,None)["contact"]["name"]=="Prueba editada"
    export=p.directory_export(None)
    wb=load_workbook(BytesIO(export.body),data_only=False)
    assert wb.active["E2"].value=="=1+1" and wb.active["E2"].data_type=="s"
    assert wb.active["F2"].value=="Empresa C"
    wb.close()
    p._save_message({"id":"saved","direction":"inbound","recipient":contact["phone"],"text":"hola","status":"received","at":123})
    assert not p.set_directory_contact_active(contact["phone"],p.DirectoryActive(active=False),None)["contact"]["active"]
    assert p.directory(None)["contacts"]==[]
    assert p.history(contact["phone"],0,None)["messages"][0]["text"]=="hola"
    assert p.set_directory_contact_active(contact["phone"],p.DirectoryActive(active=True),None)["contact"]["active"]
    assert len(p.directory(None)["contacts"])==1


def test_admin_approval_switch_separates_history(monkeypatch):
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000001")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    monkeypatch.setattr(p.whatsapp_central,'available',lambda: True)
    monkeypatch.setattr(p.whatsapp_central,'launch',lambda key: None)
    p.start(None)
    try:
        confirm_account("525550000000")
        p.inbound(p.Inbound(provider_id="original",sender="525550000001",text="old"),None)
        p.stop(None)
        p.start(None)
        confirm_account("525550000004")
        assert p.history("525550000001",0,None)["messages"]==[]
        p.inbound(p.Inbound(provider_id="original",sender="525550000001",text="new"),None)
        assert p.history("525550000001",0,None)["messages"][0]["text"]=="new"
        with pytest.raises(HTTPException) as exc:
            p.send(p.Outbound(text="stale",account="525550000000"),None)
        assert exc.value.status_code==409
        with pytest.raises(HTTPException) as exc:
            p.worker_status(p.WorkerStatus(connection="ready",account="525550000000"),None)
        assert exc.value.status_code==403
    finally:
        p.stop(None)

def test_link_control_routes_require_exact_admin():
    from app.routers.super_admin import require_super_admin
    for path in ("/start","/stop","/status","/approve-link"):
        route=next(r for r in p.router.routes if r.path=="/api/whatsapp-web/pilot"+path)
        assert any(d.call is require_super_admin for d in route.dependant.dependencies)


def test_alerts_wait_for_recovery_and_do_not_repeat(monkeypatch):
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000001")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    monkeypatch.setattr(p.whatsapp_central,'available',lambda: True)
    monkeypatch.setattr(p.whatsapp_central,'launch',lambda key: None)
    monkeypatch.setattr(p.whatsapp_central,'stop',lambda: None)
    monkeypatch.setattr(p.whatsapp_central,'running',lambda: False)
    monkeypatch.setattr(p.whatsapp_central,'exit_code',lambda: None)
    p.start(None)
    try:
        confirm_account("525550000000")
        monkeypatch.setattr(p.whatsapp_central,'running',lambda: True)
        assert not p.alert_status(None)["enabled"]
        p.configure_alerts(p.AlertConfig(enabled=True),None)
        p._monitor_alerts()
        monkeypatch.setattr(p.whatsapp_central,'running',lambda: False)
        monkeypatch.setattr(p.whatsapp_central,'exit_code',lambda: 1)
        p._monitor_alerts()
        p._monitor_alerts()
        events=p.alert_status(None)["events"]
        assert len(events)==1 and events[0]["status"]=="pending"
        assert not p._jobs
        monkeypatch.setattr(p.whatsapp_central,'running',lambda: True)
        monkeypatch.setattr(p.whatsapp_central,'exit_code',lambda: None)
        p.worker_status(p.WorkerStatus(connection="ready",account="525550000000"),None)
        p._monitor_alerts()
        job=p.poll(None)["job"]
        assert job["recipient"]=="525550000001"
        assert job["text"].startswith("[ALERTA PHYGITAL]")
        p.result(p.Result(job_id=job["id"],accepted=False),None)
        p._monitor_alerts()
        assert len(p.alert_status(None)["events"])==1
        assert p.alert_status(None)["events"][0]["status"]=="unconfirmed"
        assert p.poll(None)["job"] is None
        p.stop(None)
        p._monitor_alerts()
        assert len(p.alert_status(None)["events"])==1
    finally:
        p.stop(None)


def test_admin_delete_contact_and_scoped_history(monkeypatch):
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000001")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    monkeypatch.setattr(p,'_directory',actual_directory)
    number="525550000003"
    account="525550000000"
    data=p.DirectoryContact(phone=number,name="Prueba",store="Tienda",position="Gerente")
    p.create_directory_contact(data,None)
    for recipient,key in [(number,"one"),(number,"two"),("525550000004","other")]:
        p._save_message({"id":key,"direction":"inbound","recipient":recipient,"text":"prueba","status":"received","at":123})
    first=p.history(number,0,None)["messages"][0]
    with pytest.raises(HTTPException):
        p.delete_history(p.HistoryDeletion(account=account,recipient=number,confirmation="no"),None)
    with pytest.raises(HTTPException):
        p.delete_history(p.HistoryDeletion(account="525550000099",recipient=number,confirmation="ELIMINAR"),None)
    assert p.delete_history(p.HistoryDeletion(account=account,recipient=number,cursor=first["cursor"],confirmation="ELIMINAR"),None)["deleted"]==1
    assert len(p.history(number,0,None)["messages"])==1
    assert p.history(number,0,None)["revision"]
    assert p.delete_directory_contact(number,p.DeleteConfirmation(confirmation="ELIMINAR"),None)["deleted"]
    assert p.directory(None)["contacts"]==[]
    assert len(p.history(number,0,None)["messages"])==1
    p.create_directory_contact(data,None)
    assert len(p.directory(None)["contacts"])==1
    assert p.delete_history(p.HistoryDeletion(account=account,recipient=number,confirmation="ELIMINAR"),None)["deleted"]==1
    assert len(p.history("525550000004",0,None)["messages"])==1
    p._save_message({"id":"pending","direction":"outbound","recipient":number,"text":"test","status":"queued","at":123})
    with pytest.raises(HTTPException) as exc:
        p.delete_history(p.HistoryDeletion(account=account,confirmation="ELIMINAR"),None)
    assert exc.value.status_code==409
    p._interrupt_jobs()
    assert p.delete_history(p.HistoryDeletion(account=account,confirmation="ELIMINAR"),None)["deleted"]==2

def test_delete_routes_require_admin():
    from app.routers.super_admin import require_super_admin
    for path in ("/history/delete","/directory/contact/{number}/delete","/alerts/delete-history"):
        route=next(r for r in p.router.routes if r.path=="/api/whatsapp-web/pilot"+path)
        assert any(d.call is require_super_admin for d in route.dependant.dependencies)


def test_workspace_read_send_revoke_and_scope(monkeypatch):
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000001")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    monkeypatch.setattr(p.whatsapp_central,'available',lambda: True)
    monkeypatch.setattr(p.whatsapp_central,'launch',lambda key: None)
    with p.SessionLocal() as db:
        user=User(username="operator_test",password_hash="not-a-real-password",role="operador",is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)
        db.expunge(user)
    assert p.workspace_access(user)["mode"]=="off"
    with pytest.raises(HTTPException) as exc:
        p.workspace_status(user)
    assert exc.value.status_code==403
    p.start(None)
    try:
        confirm_account("525550000000")
        p.workspace_grant(user.id,p.WorkspaceGrant(mode="read"),None)
        view=p.workspace_status(user)
        assert view["access_mode"]=="read" and "qr" not in view and "approval_id" not in view
        assert all(not c["can_send"] for c in view["contacts"])
        with pytest.raises(HTTPException):
            p.workspace_send(p.Outbound(text="blocked"),user)
        with pytest.raises(HTTPException):
            p.workspace_enroll(p.OpenDirectoryContact(contact_id=1),user)
        p.workspace_grant(user.id,p.WorkspaceGrant(mode="send"),None)
        monkeypatch.setattr(p,"_directory",actual_directory)
        contact=p.create_directory_contact(p.DirectoryContact(phone="5550000099",name="Contacto de prueba unitaria",store="Tienda",position="Operador"),None)["contact"]
        assert p.workspace_enroll(p.OpenDirectoryContact(contact_id=contact["id"]),user)["contact"]["phone"]==contact["phone"]
        assert p.poll(None)["job"] is None
        job=p.workspace_send(p.Outbound(text="queued"),user)
        p.workspace_grant(user.id,p.WorkspaceGrant(mode="read"),None)
        assert p.poll(None)["job"] is None
        assert p.history("525550000001",0,None)["messages"][-1]["status"]=="unconfirmed"
        p.workspace_grant(user.id,p.WorkspaceGrant(mode="off"),None)
        with pytest.raises(HTTPException):
            p.workspace_history("525550000001",0,user)
        with p.SessionLocal() as db:
            db.add(UserPermission(user_id=user.id,permissions={"_configured":True,"_company_scope_configured":True}))
            db.commit()
        with pytest.raises(HTTPException) as exc:
            p.workspace_grant(user.id,p.WorkspaceGrant(mode="send"),None)
        assert exc.value.status_code==409
    finally:
        p.stop(None)

def test_workspace_permissions_admin_only():
    from app.routers.super_admin import require_super_admin
    for path in ("/workspace/users","/workspace/users/{user_id}","/start","/stop","/approve-link"):
        route=next(r for r in p.router.routes if r.path=="/api/whatsapp-web/pilot"+path)
        assert any(d.call is require_super_admin for d in route.dependant.dependencies)


def test_web_chatbot_inbound_and_manual_window(monkeypatch):
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000001")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    monkeypatch.setattr(p.whatsapp_central,'available',lambda: True)
    monkeypatch.setattr(p.whatsapp_central,'launch',lambda key: None)
    account="525550000000"
    manual="525550000001"
    incoming="525550000009"
    with p.SessionLocal() as db:
        company=Company(company_key="web-test",name="Empresa seleccionada")
        db.add(company)
        db.flush()
        store=Store(company_id=company.id,name="Tienda")
        db.add(store)
        db.commit()
        company_id,store_id=company.id,store.id
        admin=User(username="admin",password_hash="test",role="admin",is_active=True)
        db.add(admin)
        db.commit()
        db.refresh(admin)
        db.expunge(admin)
    calls=[]
    def fake_tree(db,account,recipient,provider_id,text,stores,now):
        calls.append((recipient,provider_id,stores))
        return {"should_reply":True,"reply_text":"respuesta de prueba"}
    monkeypatch.setattr(p.web_bot,"run_tree",fake_tree)
    p.start(None)
    try:
        confirm_account(account)
        # No unknown intake before explicitly enabling and selecting a company.
        assert not p.inbound(p.Inbound(provider_id="before",sender=incoming,text="hola"),None)["accepted"]
        p.set_bot_config(p.WebBotConfig(account=account,enabled=True,company_ids=[company_id]),None)
        p.inbound(p.Inbound(provider_id="first",sender=incoming,text="hola"),None)
        assert calls==[(incoming,"first",[store_id])]
        job=p.poll(None)["job"]
        assert job["recipient"]==incoming and job["text"]=="respuesta de prueba"
        p.result(p.Result(job_id=job["id"],accepted=True,provider_id="bot1"),None)
        p.inbound(p.Inbound(provider_id="first",sender=incoming,text="hola"),None)
        assert len(calls)==1 and p.poll(None)["job"] is None
        # First manual send begins the fixed window.
        manual_job=p.send(p.Outbound(text="hola desde Phygital",recipient=manual),None)
        p.poll(None)
        p.result(p.Result(job_id=manual_job["id"],accepted=True,provider_id="human1"),None)
        with p.SessionLocal() as db:
            thread=p.web_bot.thread(db,account,manual)
            deadline=thread.pause_until
            assert thread.origin=="outbound" and deadline>p.time.time()+28700
        p.inbound(p.Inbound(provider_id="manualreply",sender=manual,text="respuesta"),None)
        assert len(calls)==1
        assert p.poll(None)["job"] is None
        p.stop(None)
        p.start(None)
        confirm_account(account)
        p.inbound(p.Inbound(provider_id="afterrestart",sender=manual,text="otra respuesta"),None)
        assert len(calls)==1
        with p.SessionLocal() as db:
            assert p.web_bot.thread(db,account,manual).pause_until==deadline
        p.set_bot_mode(p.WebBotMode(account=account,recipient=manual,mode="auto"),admin)
        p.inbound(p.Inbound(provider_id="override",sender=manual,text="ayuda"),None)
        assert len(calls)==2
        p.set_bot_mode(p.WebBotMode(account=account,recipient=manual,mode="closed"),admin)
        assert p.poll(None)["job"] is None
        p.inbound(p.Inbound(provider_id="newafterclose",sender=manual,text="hola"),None)
        assert len(calls)==3
        assert p.poll(None)["job"]["recipient"]==manual
    finally:
        p.stop(None)

def test_web_chatbot_deadline_fixed_and_scoped():
    with p.SessionLocal() as db:
        a=p.web_bot.manual_send(db,"525550000000","525550000001",100)
        db.commit()
        assert a.pause_until==28900
        assert p.web_bot.effective_mode(a,28899)=="timed"
        assert p.web_bot.effective_mode(a,28900)=="auto"
        p.web_bot.manual_send(db,"525550000000","525550000001",200)
        db.commit()
        assert a.pause_until==28900
        assert p.web_bot.thread(db,"525550000008","525550000001") is None


def test_advisor_claim_transfer_and_internal_notes(monkeypatch):
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000001")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    monkeypatch.setattr(p.whatsapp_central,'available',lambda: True)
    monkeypatch.setattr(p.whatsapp_central,'launch',lambda key: None)
    account="525550000000"
    recipient="525550000001"
    with p.SessionLocal() as db:
        admin=User(username="admin",password_hash="test",role="admin",is_active=True)
        first=User(username="advisor1",password_hash="test",role="operador",is_active=True)
        second=User(username="advisor2",password_hash="test",role="operador",is_active=True)
        db.add_all([admin,first,second])
        db.commit()
        for u in (admin,first,second):
            db.refresh(u);db.expunge(u)
    p.start(None)
    try:
        confirm_account(account)
        p.workspace_grant(first.id,p.WorkspaceGrant(mode="send"),None)
        p.workspace_grant(second.id,p.WorkspaceGrant(mode="send"),None)
        with p.SessionLocal() as db:
            t=p.web_bot.new_thread(db,account,recipient,origin="inbound",now=p.time.time())
            t.mode="human"
            db.commit()
        with pytest.raises(HTTPException):
            p.workspace_send(p.Outbound(text="not claimed",recipient=recipient),first)
        def change(action,user,**extra):
            return p.update_workspace_case(p.CaseUpdate(account=account,recipient=recipient,action=action,**extra),user)
        assert p.workspace_overview(first)["waiting"]==1
        assert p.workspace_overview(first)["human"]==0
        assert change("claim",first)["owner_id"]==first.id
        assert p.workspace_overview(first)["waiting"]==0
        assert p.workspace_overview(first)["human"]==1
        with pytest.raises(HTTPException):
            change("claim",second)
        with pytest.raises(HTTPException):
            p.workspace_send(p.Outbound(text="blocked",recipient=recipient),second)
        change("note",first,text="Nota privada")
        change("priority",first,priority="alta")
        info=p.workspace_case(account,recipient,admin)
        assert info["notes"][0]["text"]=="Nota privada" and info["priority"]=="alta"
        assert p.poll(None)["job"] is None
        job=p.workspace_send(p.Outbound(text="queued before transfer",recipient=recipient),first)
        with pytest.raises(HTTPException):
            change("assign",first,owner_id=second.id)
        assert change("assign",admin,owner_id=second.id)["owner_id"]==second.id
        assert p.poll(None)["job"] is None
        assert p.history(recipient,0,None)["messages"][-1]["status"]=="unconfirmed"
        assert change("claim",second)["owned_by_me"]
        p.set_bot_mode(p.WebBotMode(account=account,recipient=recipient,mode="closed"),second)
        assert not p.workspace_case(account,recipient,admin)["owner_id"]
        assert p.workspace_case(account,recipient,admin)["notes"][0]["text"]=="Nota privada"
    finally:
        p.stop(None)


def test_photo_received_in_auto_timed_human_and_closed_modes(monkeypatch):
    import base64
    from io import BytesIO
    from PIL import Image
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000001")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    monkeypatch.setattr(p.whatsapp_central,'available',lambda: True)
    monkeypatch.setattr(p.whatsapp_central,'launch',lambda key: None)
    account="525550000000"
    recipient="525550000001"
    output=BytesIO()
    Image.new("RGB",(32,32),"blue").save(output,format="PNG")
    encoded=base64.b64encode(output.getvalue()).decode()
    with p.SessionLocal() as db:
        admin=User(username="admin",password_hash="test",role="admin",is_active=True)
        reader=User(username="reader",password_hash="test",role="lector",is_active=True)
        company=Company(company_key="photo-test",name="Empresa de prueba")
        db.add_all([admin,reader,company]);db.flush()
        db.add(Store(company_id=company.id,name="Sucursal"))
        company_id=company.id
        db.commit()
        for u in (admin,reader):
            db.refresh(u);db.expunge(u)
    monkeypatch.setattr(p.web_bot,"run_tree",lambda *args: pytest.fail("Photo must not advance tree"))
    p.start(None)
    try:
        confirm_account(account)
        p.set_bot_config(p.WebBotConfig(account=account,enabled=True,company_ids=[company_id]),None)
        for index,mode in enumerate(("auto","timed","human","closed")):
            with p.SessionLocal() as db:
                t=p.web_bot.new_thread(db,account,recipient,origin="inbound",now=p.time.time())
                t.mode=mode
                if mode=="timed":t.pause_until=p.time.time()+3600
                db.commit()
            data=p.Inbound(provider_id="photo"+str(index),sender=recipient,text="Pantalla",is_photo=True,photo_b64=encoded)
            assert p.inbound(data,None)["photo_saved"]
            assert p.inbound(data,None)["duplicate"]
            with p.SessionLocal() as db:
                assert p.web_bot.thread(db,account,recipient).mode==("auto" if mode=="closed" else mode)
        rows=p.history(recipient,0,None)["messages"]
        assert len(rows)==4 and all(x["photo"]["content_type"]=="image/jpeg" for x in rows)
        assert all("Pantalla" in x["text"] for x in rows)
        cursor=rows[0]["cursor"]
        result=p.workspace_photo(cursor,account,recipient,admin)
        assert result.media_type=="image/jpeg"
        assert result.body.startswith(b"\xff\xd8")
        assert result.headers["cache-control"]=="private, no-store"
        with pytest.raises(HTTPException) as exc:
            p.workspace_photo(cursor,account,recipient,reader)
        assert exc.value.status_code==403
        with pytest.raises(HTTPException) as exc:
            p.workspace_photo(cursor,account,"525550000002",admin)
        assert exc.value.status_code==404
        failed=p.Inbound(provider_id="badphoto",sender=recipient,is_photo=True,photo_b64="not valid base64")
        assert not p.inbound(failed,None)["photo_saved"]
        last=p.history(recipient,0,None)["messages"][-1]
        assert not last["photo"] and "No se pudo recuperar" in last["text"]
        unknown=p.Inbound(provider_id="first-photo",sender="525550000009",is_photo=True,photo_b64=encoded)
        assert p.inbound(unknown,None)["photo_saved"]
        assert p.history("525550000009",0,None)["messages"][0]["photo"]
        assert p.poll(None)["job"] is None
        p.delete_history(p.HistoryDeletion(account=account,recipient=recipient,cursor=cursor,confirmation="ELIMINAR"),None)
        with p.SessionLocal() as db:
            assert db.get(WhatsAppWebPhoto,cursor) is None
            assert db.query(WhatsAppWebPhoto).count()==4
    finally:
        p.stop(None)


def test_overview_without_whatsapp_grant_preserves_company_scope():
    from app.models import UserPermission, UserCompanyAccess, Conversation, HelpRequest, SupportTicket
    with p.SessionLocal() as db:
        user=User(username="restricted-reader",password_hash="test",role="lector",is_active=True)
        a=Company(company_key="scope-a",name="Visible")
        b=Company(company_key="scope-b",name="Invisible")
        db.add_all([user,a,b]);db.flush()
        db.add(UserPermission(user_id=user.id,permissions={"_company_scope_configured":True}))
        db.add(UserCompanyAccess(user_id=user.id,company_id=a.id))
        for company in (a,b):
            conv=Conversation(company_id=company.id,wa_user_id="private",status="open")
            db.add(conv);db.flush()
            db.add(SupportTicket(company_id=company.id,conversation_id=conv.id,subject="Caso"))
            db.add(HelpRequest(company_id=company.id,conversation_id=conv.id,wa_user_id="private",body="Caso"))
        db.commit();db.refresh(user);db.expunge(user)
    result=p.workspace_overview(user)
    assert result["workspace_access"] is False
    assert result["tickets"]==1 and result["waiting"]==1
    assert result["distribution"]==[{"company":"Visible","count":1}]
    assert result["pending"][0]["company"]=="Visible"
    assert "recipient" not in result["pending"][0]
    with pytest.raises(HTTPException):
        p.workspace_status(user)
    with pytest.raises(HTTPException) as exc:
        p.workspace_grant(user.id,p.WorkspaceGrant(mode="send"),None)
    assert exc.value.status_code==422


def test_permission_matrix_update_preserves_company_scope():
    from app.routers.access_control import update_matrix_permissions, PermissionMatrixUpdate
    from app.models import AuditLog
    with p.SessionLocal() as db:
        AuditLog.__table__.create(db.get_bind(),checkfirst=True)
        admin=User(username="admin",password_hash="test",role="admin",is_active=True)
        user=User(username="operator",password_hash="test",role="operador",is_active=True)
        company=Company(company_key="matrix",name="Matriz")
        db.add_all([admin,user,company]);db.flush()
        db.add(UserPermission(user_id=user.id,permissions={"_company_scope_configured":True}))
        db.add(UserCompanyAccess(user_id=user.id,company_id=company.id))
        db.commit()
        result=update_matrix_permissions(user.id,PermissionMatrixUpdate(permissions={"view_reports":True}),admin,db)
        assert result["permissions"]["view_reports"] is True
        assert result["permissions"]["view_requests"] is True
        assert user.role=="operador"
        assert p.allowed_company_ids(db,user)=={company.id}


def test_history_company_cards_and_linked_photo_scope():
    from app.models import Message, CaseAttachment
    from app.routers.access_control import history_company_summary
    from app.routers.case_management_patch import conversation_photo_metadata, download_attachment
    with p.SessionLocal() as db:
        Message.__table__.create(db.get_bind(), checkfirst=True)
        CaseAttachment.__table__.create(db.get_bind(), checkfirst=True)
        user=User(username="history-reader",password_hash="test",role="lector",is_active=True)
        a=Company(company_key="visible",name="Visible")
        b=Company(company_key="hidden",name="Hidden")
        db.add_all([user,a,b]);db.flush()
        db.add(UserPermission(user_id=user.id,permissions={"_company_scope_configured":True}))
        db.add(UserCompanyAccess(user_id=user.id,company_id=a.id))
        first=Conversation(company_id=a.id,wa_user_id="test",status="closed")
        second=Conversation(company_id=b.id,wa_user_id="test",status="open")
        db.add_all([first,second]);db.flush()
        tickets=[SupportTicket(company_id=c.company_id,conversation_id=c.id,subject="Case") for c in (first,second)]
        messages=[Message(conversation_id=c.id,direction="inbound",body="[Imagen recibida]") for c in (first,second)]
        db.add_all(tickets+messages);db.flush()
        images=[CaseAttachment(ticket_id=t.id,message_id=m.id,filename="test.jpg",content_type="image/jpeg",size_bytes=3,data=b"abc") for t,m in zip(tickets,messages)]
        unlinked=CaseAttachment(ticket_id=tickets[0].id,filename="unlinked.jpg",content_type="image/jpeg",size_bytes=3,data=b"abc")
        db.add_all(images+[unlinked]);db.commit()
        summary=history_company_summary(user,db)
        assert len(summary)==1 and summary[0]["id"]==a.id
        assert summary[0]["total"]==1 and summary[0]["closed"]==1
        photos=conversation_photo_metadata(first.id,user,db)
        assert [x["id"] for x in photos]==[images[0].id]
        with pytest.raises(HTTPException) as exc:
            conversation_photo_metadata(second.id,user,db)
        assert exc.value.status_code==403
        with pytest.raises(HTTPException) as exc:
            download_attachment(tickets[1].id,images[1].id,user,db)
        assert exc.value.status_code==403
