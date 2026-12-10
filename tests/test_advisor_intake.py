from types import SimpleNamespace
import re
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.database import Base
from app.models import Company, Store, Conversation, ConversationChannel, Message, HelpRequest, SupportTicket, AppNotification
from app.routers import local_bridge, ticketed_local_bridge
from app.services import advisor_intake, ticketing

@pytest.fixture
def context(monkeypatch):
    engine=create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    monkeypatch.setattr(ticketing,'notify_ticket',lambda *a,**k:None)
    with sessionmaker(bind=engine)() as db:
        company=Company(company_key='SEVEN-CCK',name='IQOS',decision_tree={'identificacion':{'aliases':['IQOS']}})
        db.add(company)
        db.flush()
        store=Store(company_id=company.id,name='Seven Lamartine')
        db.add(store)
        db.commit()
        yield db,company,store
    engine.dispose()

def message(store,number,key,text):
    return local_bridge.LocalInbound(package_name='com.whatsapp.w4b',device_id='web:525550000000',
        notification_key=key,sender=number,sender_key='web:525550000000:'+number,text=text,can_reply=True,
        selected_store_ids=[store.id],metadata={'transport':'whatsapp_web','account':'525550000000'})

def test_direct_request_collects_details_then_blocks(context):
    db,company,store=context
    actor=SimpleNamespace(username='test')
    number='525550001234'
    first=advisor_intake.handle(db,message(store,number,'one','Quiero hablar con un asesor'),actor)
    assert first['action']=='advisor_details'
    assert db.query(HelpRequest).count()==0
    assert db.query(SupportTicket).count()==0
    final=advisor_intake.handle(db,message(store,number,'two','Empresa: IQOS; Tienda: Seven Lamartine; Nombre: Juan Pérez'),actor)
    assert final['advisor_waiting'] and final['should_reply']
    assert re.fullmatch(r'IQOS-\d{8}-1234',final['ticket_code'])
    assert db.query(HelpRequest).count()==1
    assert db.get(Conversation,final['conversation_id']).status=='bot_paused'
    assert db.query(AppNotification).filter_by(event_type='help_request_new').count()==2
    assert not advisor_intake.handle(db,message(store,number,'three','¿Hay alguien?'),actor)['should_reply']
    assert db.query(HelpRequest).count()==1
    assert ticketed_local_bridge._ticket_from_text(db,final['ticket_code'],company.id).id==final['ticket_id']

def test_mid_chat_requests_reason_and_sm_is_not_misclassified(context):
    db,company,store=context
    actor=SimpleNamespace(username='test')
    number='525550005678'
    data=message(store,number,'old','IQOS')
    c=Conversation(company_id=company.id,wa_user_id=local_bridge._local_user_id(data),state='inicio',status='open')
    db.add(c)
    db.flush()
    db.add(ConversationChannel(conversation_id=c.id,company_id=company.id,store_id=store.id))
    db.add(Message(conversation_id=c.id,direction='inbound',sender=c.wa_user_id,body='IQOS',raw_payload={'customer_name':'Ana'}))
    db.commit()
    first=advisor_intake.handle(db,message(store,number,'mid','asesor'),actor)
    assert first['action']=='advisor_reason' and 'Describe brevemente' in first['reply_text']
    assert db.query(HelpRequest).count()==0
    final=advisor_intake.handle(db,message(store,number,'reason','La pantalla está apagada'),actor)
    assert final['advisor_waiting'] and final['company_name']=='IQOS'
    assert 'pantalla' in db.get(SupportTicket,final['ticket_id']).description
    new='525550009999'
    advisor_intake.handle(db,message(store,new,'sm1','assesor'),actor)
    unknown=advisor_intake.handle(db,message(store,new,'sm2','Empresa: Sin marca; Tienda: Sucursal 10; Nombre: Luis'),actor)
    assert re.fullmatch(r'SM-\d{8}-9999',unknown['ticket_code'])
    assert not unknown['company_identified']
    assert not db.query(Company).filter_by(company_key='SM').one().is_active

def test_same_suffix_unique_and_legacy_unchanged(context):
    db,company,store=context
    actor=SimpleNamespace(username='test')
    codes=[]
    for i,number in enumerate(('525550001234','525551001234')):
        advisor_intake.handle(db,message(store,number,f's{i}','asesor'),actor)
        result=advisor_intake.handle(db,message(store,number,f'f{i}','IQOS / Seven Lamartine / Ana'),actor)
        codes.append(result['ticket_code'])
    assert codes[1]==codes[0]+'-02'
    ticket=db.query(SupportTicket).first()
    assert ticketing.ticket_code(ticket,company,store)==codes[0]
