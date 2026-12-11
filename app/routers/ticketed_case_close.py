from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..auth import require_case_closer, require_operator
from ..database import get_db
from ..models import AuditLog, Company, Conversation, HelpRequest, Message, Store, User
from ..schemas import HelpRequestStatus
from ..services.ticketing import close_ticket, ticket_code
from ..services.user_access import require_company_access
from . import dashboard, local_bridge

router = APIRouter(prefix='/api', tags=['ticket-case-close'])


def _ticket_result(ticket, db: Session) -> dict:
    if not ticket:
        return {}
    company = db.get(Company, ticket.company_id)
    store = db.get(Store, ticket.store_id) if ticket.store_id else None
    return {
        'ticket_id': ticket.id,
        'ticket_code': ticket_code(ticket, company, store),
    }


@router.post('/conversaciones/{conversation_id}/cerrar')
def close_conversation_with_ticket(
    conversation_id: int,
    resultado: str = Query(default='resolved'),
    admin: User = Depends(require_case_closer),
    db: Session = Depends(get_db),
):
    if resultado not in ('resolved', 'ignored'):
        raise HTTPException(status_code=422, detail='Resultado inválido')
    conversation = db.query(Conversation).filter(
        Conversation.id == conversation_id
    ).with_for_update().first()
    if not conversation:
        raise HTTPException(status_code=404, detail='Conversación no encontrada')
    require_company_access(db, admin, conversation.company_id)
    previous = conversation.status
    # Closing from the dashboard is silent. The next inbound message can start
    # its own conversation; never enqueue a post-close yes/no menu.
    conversation.status = 'closed'
    conversation.state = 'closed_previous_ticket'
    help_rows = db.query(HelpRequest).filter(
        HelpRequest.conversation_id == conversation_id,
        HelpRequest.status.in_(['new', 'reviewing']),
    ).all()
    for request in help_rows:
        request.status = resultado
    cancelled = _cancel_post_close_prompts(db, conversation_id)
    db.add(AuditLog(username=admin.username, action='cerrar_conversacion',
        entity='conversation', entity_id=str(conversation_id),
        details={'status_before': previous, 'status_after': 'closed',
                 'resultado': resultado, 'help_requests_closed': [x.id for x in help_rows],
                 'post_close_prompt': False, 'cancelled_prompts': cancelled}))
    ticket = close_ticket(db, conversation=conversation, username=admin.username, result=resultado)
    db.commit()
    return {'status': 'ok', 'conversation_id': conversation_id, 'resultado': resultado,
            'help_requests_closed': len(help_rows), 'chatbot_resumed': False,
            'post_close_prompt': False, **_ticket_result(ticket, db)}


@router.patch('/help-requests/{request_id}')
def update_help_request_with_ticket(
    request_id: int,
    data: HelpRequestStatus,
    user: User = Depends(require_case_closer),
    db: Session = Depends(get_db),
):
    existing = db.get(HelpRequest, request_id)
    if not existing:
        raise HTTPException(status_code=404, detail='Solicitud no encontrada')
    require_company_access(db, user, existing.company_id)
    result = dashboard.update_help_request(
        request_id=request_id,
        data=data,
        user=user,
        db=db,
    )
    if data.status in ('resolved', 'ignored'):
        request = db.get(HelpRequest, request_id)
        conversation = db.get(Conversation, request.conversation_id) if request and request.conversation_id else None
        if conversation:
            conversation.status = 'closed'
            conversation.state = 'closed_previous_ticket'
            _cancel_post_close_prompts(db, conversation.id)
        result['chatbot_resumed'] = False
        result['post_close_prompt'] = False
        ticket = close_ticket(
            db,
            conversation=conversation,
            username=user.username,
            result=data.status,
        ) if conversation else None
        db.commit()
        result.update(_ticket_result(ticket, db))
    return result


def _is_post_close_prompt(message):
    body = ' '.join(str(message.body or '').casefold().split())
    return (message.sender == 'bot' and
            'quieres reportar otro problema?' in body and
            'abrir un reporte nuevo' in body)


def _cancel_post_close_prompts(db, conversation_id):
    rows = db.query(Message).filter(
        Message.conversation_id == conversation_id,
        Message.direction == 'outbound',
        Message.sender == 'bot',
        Message.body.ilike('%abrir un reporte nuevo%'),
    ).all()
    cancelled = []
    for row in rows:
        payload = dict(row.raw_payload or {})
        if _is_post_close_prompt(row) and payload.get('delivery_status') == 'requested':
            payload['delivery_status'] = 'cancelled'
            payload['error'] = 'Menú posterior al cierre deshabilitado'
            row.raw_payload = payload
            cancelled.append(row.id)
    return cancelled


@router.get('/local-bridge/manual-pending')
def manual_pending_without_close_prompt(device_id: str, operator: User = Depends(require_operator),
                                        db: Session = Depends(get_db)):
    # This router is registered before the legacy Android polling router.
    # Cancel only the exact unwanted automatic message; preserve actual replies.
    pending = local_bridge.manual_pending(device_id=device_id, operator=operator, db=db)
    result = []
    cancelled = False
    for item in pending:
        row = db.get(Message, item['message_id'])
        if row and _is_post_close_prompt(row):
            _cancel_post_close_prompts(db, row.conversation_id)
            cancelled = True
            continue
        result.append(item)
    if cancelled:
        db.commit()
    return result
