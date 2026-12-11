"""Shared advisor intake for Web and Android text flows."""
import re
from datetime import datetime
from ..models import Company, Store, Conversation, ConversationChannel, Message, HelpRequest, SupportTicket, AuditLog
from .company_routing import detect_company, normalize
from .decision_tree import match_response_with_action
from .notifications import emit_notification
from .ticketing import ensure_ticket, ticket_code

DETAILS = '__advisor_details__'
REASON = '__advisor_reason__'
WAITING = '__advisor_waiting__'
SM_KEY = 'SM'

def requested(text):
    value = normalize(text)
    return bool(re.search(r'\b(asesor[a]?|assesor[a]?|humano|atencion humana|hablar con alguien|hablar con una persona)\b',value))

def _context(db, conversation):
    rows = db.query(Message).filter_by(conversation_id=conversation.id,direction='inbound').order_by(Message.id.desc()).limit(40).all()
    for row in rows:
        value = (row.raw_payload or {}).get('advisor_context')
        if isinstance(value,dict):
            return dict(value)
    return {}

def _details(text):
    fields={}
    for line in re.split(r'[\n;|]+',text):
        match=re.match(r'\s*(empresa|marca|tienda|sucursal|nombre|nombre y puesto)\s*:\s*(.+)',line,re.I)
        if match:
            key=normalize(match.group(1))
            fields[{'marca':'empresa','sucursal':'tienda','nombre y puesto':'nombre'}.get(key,key)]=match.group(2).strip()[:160]
    if fields:
        return fields
    pieces=[p.strip() for p in re.split(r'\s+/\s+|\s+-\s+|[\n;|,]+',text) if p.strip()]
    if len(pieces)>=3:
        return dict(zip(('empresa','tienda','nombre'),[p[:160] for p in pieces[:3]]))
    return {}

def _selected_company(db,text,stores):
    company,meta=detect_company(db,text,fallback=None)
    if company and meta.get('matched') and any(s.company_id==company.id for s in stores):
        return company
    return None

def _company_from_history(db,conversation,stores):
    rows=db.query(Message).filter_by(conversation_id=conversation.id,direction='inbound').order_by(Message.id.desc()).limit(40).all()
    for row in rows:
        company=_selected_company(db,row.body or '',stores)
        if company:
            return company
    return None

def _name_from_history(db,conversation):
    rows=db.query(Message).filter_by(conversation_id=conversation.id,direction='inbound').order_by(Message.id.desc()).limit(40).all()
    for row in rows:
        name=(row.raw_payload or {}).get('customer_name')
        if name:
            return str(name)[:160]
    return ''

def _sm_company(db):
    row=db.query(Company).filter_by(company_key=SM_KEY).first()
    if row is None:
        # Reserved internal bucket, not an enabled chatbot company.
        row=Company(company_key=SM_KEY,name='Sin marca (SM)',is_active=False,decision_tree={})
        db.add(row)
        db.flush()
    return row

def _save_inbound(db,data,conversation,provider_id,ctx):
    row=Message(conversation_id=conversation.id,direction='inbound',sender=conversation.wa_user_id,
        body=data.text,provider_message_id=provider_id,
        raw_payload={'provider':data.metadata.get('transport','android_notification'),
            'device_id':data.device_id,'package_name':data.package_name,
            'notification_key':data.notification_key,'post_time':data.post_time,
            'reply_capable':bool(data.can_reply),
            'sender_display':data.sender,'sender_key':data.sender_key,
            'advisor_context':dict(ctx),'metadata':data.metadata})
    db.add(row)
    db.flush()
    return row

def _reply(db,data,conversation,text,action,*,paused=False,ticket=None,company=None,store=None):
    outbound=None
    if text:
        outbound=Message(conversation_id=conversation.id,direction='outbound',sender='bot',body=text,
            raw_payload={'transport':data.metadata.get('transport','android_notification'),
                         'delivery_status':'requested' if data.can_reply else 'not_reply_capable',
                         'can_reply':data.can_reply,'device_id':data.device_id,
                         'notification_key':data.notification_key,'advisor_intake':True})
        db.add(outbound)
        db.flush()
    db.commit()
    return {'status':'ok','action':action,'conversation_id':conversation.id,
            'reply_text':text if data.can_reply else '',
            'should_reply':bool(text and data.can_reply),
            'outbound_message_id':outbound.id if outbound else None,
            'chatbot_paused':paused,'advisor_waiting':paused,
            'company_key':company.company_key if company else None,
            'company_name':company.name if company else None,
            'company_identified':bool(company and company.company_key!=SM_KEY),
            'store_name':store.name if store else None,
            'ticket_id':ticket.id if ticket else None,
            'ticket_code':ticket_code(ticket,company,store) if ticket else None}

def _details_prompt(ctx):
    missing=[label for key,label in [('empresa','Empresa o marca (o escribe SIN MARCA)'),('tienda','Tienda o sucursal'),('nombre','Tu nombre')] if not ctx.get(key)]
    return ('👤 Claro, te comunicaré con un asesor. Para continuar, compárteme:\n'
            + '\n'.join('• '+x for x in missing)
            + '\n\nEjemplo: Empresa: IQOS; Tienda: Seven Lamartine; Nombre: Juan Pérez.')

def _finalize(db,data,conversation,channel,ctx,inbound,stores,operator):
    company=_selected_company(db,ctx.get('empresa',''),stores) or _sm_company(db)
    store=None
    if company.company_key!=SM_KEY:
        matches=[s for s in stores if s.company_id==company.id and normalize(s.name)==normalize(ctx.get('tienda',''))]
        if len(matches)==1:
            store=matches[0]
    existing=db.query(SupportTicket).filter_by(conversation_id=conversation.id).first()
    if existing and existing.company_id!=company.id:
        # Never reassign a ticket belonging to another brand.
        conversation.status='closed'
        conversation=Conversation(company_id=company.id,wa_user_id=conversation.wa_user_id,state=WAITING,status='bot_paused')
        db.add(conversation)
        db.flush()
        channel=ConversationChannel(conversation_id=conversation.id)
        db.add(channel)
        inbound.conversation_id=conversation.id
    conversation.company_id=company.id
    conversation.state=WAITING
    conversation.status='bot_paused'
    conversation.updated_at=datetime.utcnow()
    channel.company_id=company.id
    channel.store_id=store.id if store else None
    channel.phone_number_id=('web:'+str(data.metadata.get('account','')))[:80] if data.metadata.get('transport')=='whatsapp_web' else f'android:{data.device_id}'[:80]
    description=('Empresa: '+ctx.get('empresa','Sin marca')+'\nTienda: '+ctx.get('tienda','No identificada')+
                 '\nNombre: '+ctx.get('nombre','No proporcionado')+'\nSituación: '+ctx.get('reason','Solicitud de asesor'))[:4000]
    inbound.raw_payload={**(inbound.raw_payload or {}),'advisor_context':dict(ctx),'customer_name':ctx.get('nombre','')}
    db.flush()
    ticket=ensure_ticket(db,company=company,store=store,conversation=conversation,description=description)
    ticket.subject='Solicitud de asesor'
    ticket.description=description
    # Persist an actual help request, without the previous timed auto-resume.
    help_row=db.query(HelpRequest).filter(HelpRequest.conversation_id==conversation.id,HelpRequest.status.in_(['new','reviewing'])).first()
    if not help_row:
        help_row=HelpRequest(company_id=company.id,conversation_id=conversation.id,wa_user_id=conversation.wa_user_id,
            body=description,reason='advisor_intake',status='new',is_known_contact=False,is_group=False)
        db.add(help_row)
        db.flush()
    code=ticket_code(ticket,company,store)
    details={'help_request_id':help_row.id,'ticket_id':ticket.id,'ticket_code':code,'company_id':company.id,
             'company':company.name,'store':ctx.get('tienda','No identificada'),'conversation_id':conversation.id}
    for audience in ('admin','operator'):
        emit_notification(db,audience=audience,event_type='help_request_new',
            title=f'Asesor solicitado · {company.name} · {code}',
            body=description,event_key=f'advisor:{help_row.id}:{audience}',details=details)
    db.add(AuditLog(username=operator.username,action='advisor_handoff',entity='conversation',
                    entity_id=str(conversation.id),details=details))
    return _reply(db,data,conversation,
        f'👤 Te estamos conectando con un asesor. Por favor espera un momento; a la brevedad serás atendido.\n\n🎫 Ticket: {code}',
        'advisor_handoff',paused=True,ticket=ticket,company=company,store=store)

def handle(db,data,operator):
    from ..routers import local_bridge
    if data.is_group or data.package_name not in local_bridge.ALLOWED_PACKAGES:
        return None
    identity=local_bridge._local_user_id(data)
    conversation=db.query(Conversation).filter(Conversation.wa_user_id==identity,
        Conversation.status.in_(['open','help_pending','human_active','bot_paused'])).order_by(Conversation.updated_at.desc(),Conversation.id.desc()).first()
    state=conversation.state if conversation else ''
    pending=state in (DETAILS,REASON,WAITING)
    explicit=requested(data.text) or local_bridge._explicit_human_request(data.text)
    # Numeric menu choices explicitly mapped to human handoff are also honored.
    if conversation and not pending and conversation.status=='open' and not explicit and conversation.company_id:
        company=db.get(Company,conversation.company_id)
        if company and state in (company.decision_tree or {}).get('nodos',{}):
            _,_,_,action=match_response_with_action(company.decision_tree,state,data.text)
            explicit=str(action or '').split(':',1)[0] in ('human_help','human_help_ack')
    if not pending and not explicit:
        return None
    if conversation and conversation.status!='open' and state!=WAITING:
        return None
    provider_id=local_bridge._provider_message_id(data)
    duplicate=db.query(Message).filter_by(provider_message_id=provider_id).first()
    if duplicate:
        ticket=db.query(SupportTicket).filter_by(conversation_id=duplicate.conversation_id).first()
        return {'status':'duplicate','should_reply':False,'conversation_id':duplicate.conversation_id,
                'inbound_message_id':duplicate.id,'ticket_id':ticket.id if ticket and ticket.status!='closed' else None}
    stores=local_bridge._selected_stores(data,db)
    if state==WAITING:
        inbound=_save_inbound(db,data,conversation,provider_id,_context(db,conversation))
        ticket=db.query(SupportTicket).filter_by(conversation_id=conversation.id).first()
        company=db.get(Company,conversation.company_id) if conversation.company_id else None
        store=db.get(Store,ticket.store_id) if ticket and ticket.store_id else None
        result=_reply(db,data,conversation,'','advisor_waiting',paused=True,
                      ticket=ticket if ticket and ticket.status!='closed' else None,company=company,store=store)
        result['inbound_message_id']=inbound.id
        return result
    channel=db.query(ConversationChannel).filter_by(conversation_id=conversation.id).first() if conversation else None
    if state not in (DETAILS,REASON):
        had_history=bool(conversation and db.query(Message.id).filter_by(conversation_id=conversation.id,direction='inbound').first())
        ctx={'mid_chat':had_history}
        if had_history:
            identified=_company_from_history(db,conversation,stores)
            if identified:
                ctx['empresa']=identified.name
                ctx['nombre']=_name_from_history(db,conversation)
                store=db.get(Store,channel.store_id) if channel and channel.store_id else None
                if store and store.company_id==identified.id:
                    ctx['tienda']=store.name
        if conversation is None:
            conversation=Conversation(company_id=None,wa_user_id=identity,state=DETAILS,status='open')
            db.add(conversation)
            db.flush()
        if channel is None:
            channel=ConversationChannel(conversation_id=conversation.id,phone_number_id=f'android:{data.device_id}'[:80])
            db.add(channel)
        # Mid-chat always ask for the symptom, even without a known brand.
        # An unresolved brand is routed to SM, never a guessed company.
        if had_history:
            conversation.state=REASON
            _save_inbound(db,data,conversation,provider_id,ctx)
            return _reply(db,data,conversation,'👤 Claro. Describe brevemente la situación en un solo mensaje y te comunicaré con un asesor.','advisor_reason')
        conversation.state=DETAILS
        _save_inbound(db,data,conversation,provider_id,ctx)
        return _reply(db,data,conversation,_details_prompt(ctx),'advisor_details')
    ctx=_context(db,conversation)
    if channel is None:
        channel=ConversationChannel(conversation_id=conversation.id)
        db.add(channel)
    if state==DETAILS:
        provided=_details(data.text)
        missing=[k for k in ('empresa','tienda','nombre') if not ctx.get(k)]
        if not provided and len(missing)==1 and not requested(data.text):
            provided={missing[0]:data.text.strip()[:160]}
        elif not provided and not requested(data.text) and missing:
            # Allow one field per message in the displayed order.
            provided={missing[0]:data.text.strip()[:160]}
        for key,value in provided.items():
            if value.strip():
                ctx[key]=value
        inbound=_save_inbound(db,data,conversation,provider_id,ctx)
        if not all(ctx.get(k) for k in ('empresa','tienda','nombre')):
            return _reply(db,data,conversation,_details_prompt(ctx),'advisor_details')
        if ctx.get('mid_chat'):
            conversation.state=REASON
            return _reply(db,data,conversation,'👤 Gracias. Describe brevemente la situación y te comunicaré con un asesor.','advisor_reason')
        return _finalize(db,data,conversation,channel,ctx,inbound,stores,operator)
    if requested(data.text) or len(data.text.strip())<3:
        _save_inbound(db,data,conversation,provider_id,ctx)
        return _reply(db,data,conversation,'Describe brevemente la situación para que el asesor pueda ayudarte.','advisor_reason')
    ctx['reason']=data.text.strip()[:2000]
    if not ctx.get('empresa'):
        identified=_selected_company(db,data.text,stores)
        ctx['empresa']=identified.name if identified else 'Sin marca'
    inbound=_save_inbound(db,data,conversation,provider_id,ctx)
    return _finalize(db,data,conversation,channel,ctx,inbound,stores,operator)
