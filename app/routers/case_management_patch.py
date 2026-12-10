import io
import os
import zipfile

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth import get_current_user, require_admin, require_operator
from ..database import get_db
from ..models import AIAdminMessage, AILearningPoint, CaseAttachment, Company, Conversation, Message, Store, SupportTicket, User
from ..services.ai_learning import admin_chat, learning_status
from ..services.case_event_notifications import send_case_event_email
from ..services.case_reports import build_chat_pdf, build_summary_pdf
from ..services.ticketing import add_ticket_followup, ticket_code, ticket_dict, ticket_tracking
from ..services.user_access import allowed_company_ids, can_access_company, has_permission, require_user_permission

router = APIRouter(prefix='/api', tags=['case-management'])
MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024


class TicketFollowupCreate(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    status_label: str = Field(default='En atención', min_length=1, max_length=80)


class LearningDecision(BaseModel):
    status: str = Field(pattern='^(approved|rejected|pending)$')
    problem: str | None = Field(default=None, max_length=4000)
    solution: str | None = Field(default=None, max_length=4000)
    confidence: int | None = Field(default=None, ge=0, le=100)


class AIChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=6000)
    company_id: int | None = None


def _ticket_or_404(ticket_id: int, db: Session) -> SupportTicket:
    ticket = db.get(SupportTicket, ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail='Ticket no encontrado')
    return ticket


def _ticket_context(ticket: SupportTicket, db: Session):
    company = db.get(Company, ticket.company_id)
    store = db.get(Store, ticket.store_id) if ticket.store_id else None
    conversation = db.get(Conversation, ticket.conversation_id)
    return company, store, conversation


def _primary_admin(user: User) -> User:
    expected = (os.getenv('BOOTSTRAP_ADMIN_USERNAME') or '').strip()
    if user.role != 'admin' or (expected and user.username != expected):
        raise HTTPException(status_code=403, detail='Esta sección es exclusiva del administrador principal')
    return user


def _ai_viewer(user: User) -> User:
    if user.role not in {'admin', 'gerente'}:
        raise HTTPException(status_code=403, detail='La visualización de IA está disponible para administrador y gerente')
    if user.role == 'admin':
        _primary_admin(user)
    return user


def _scoped_learning_query(db: Session, user: User):
    query = db.query(AILearningPoint)
    if user.role == 'gerente':
        allowed = allowed_company_ids(db, user)
        if allowed is not None:
            if not allowed:
                return query.filter(AILearningPoint.id == -1)
            query = query.filter(
                (AILearningPoint.company_id.in_(allowed)) |
                (AILearningPoint.company_id.is_(None))
            )
    return query


def _scoped_learning_status(db: Session, user: User) -> dict:
    if user.role == 'admin':
        return learning_status(db)
    rows = _scoped_learning_query(db, user).all()
    approved = sum(1 for row in rows if row.status == 'approved')
    pending = sum(1 for row in rows if row.status == 'pending')
    rejected = sum(1 for row in rows if row.status == 'rejected')
    companies = len({row.company_id for row in rows if row.company_id})
    score = min(100, approved * 4 + min(20, companies * 5))
    level = 'Inicial' if score < 20 else 'Aprendiendo' if score < 50 else 'Operativo' if score < 80 else 'Avanzado'
    return {
        'enabled': True,
        'configured': False,
        'provider': 'manager_view',
        'model': 'visualización de aprendizaje',
        'score': score,
        'level': level,
        'approved_points': approved,
        'pending_points': pending,
        'rejected_points': rejected,
        'companies_with_learning': companies,
    }


@router.post('/tickets/{ticket_id}/seguimiento')
def add_followup_with_email(ticket_id: int, data: TicketFollowupCreate, operator: User = Depends(require_operator), db: Session = Depends(get_db)):
    ticket = _ticket_or_404(ticket_id, db)
    previous = ticket_tracking(db, ticket).get('status_label')
    add_ticket_followup(db, ticket=ticket, username=operator.username, message=data.message, status_label=data.status_label)
    db.flush()
    if str(previous or '').strip().lower() != data.status_label.strip().lower():
        send_case_event_email(db, ticket=ticket, event='status_changed')
    db.commit()
    company, store, _ = _ticket_context(ticket, db)
    return ticket_dict(ticket, company, store, db=db)


def _check_photo_ticket(db, user, ticket):
    if not can_access_company(db, user, ticket.company_id) or not any(
        has_permission(db, user, key) for key in ('view_conversations', 'view_reports', 'close_cases')
    ):
        raise HTTPException(status_code=403, detail='No tienes acceso a las evidencias de este caso')


@router.get('/conversaciones/{conversation_id}/fotografias')
def conversation_photo_metadata(conversation_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    require_user_permission(db, user, 'view_conversations')
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail='Conversación no encontrada')
    allowed = allowed_company_ids(db, user)
    if allowed is not None and conversation.company_id not in allowed:
        raise HTTPException(status_code=403, detail='No tienes acceso a esta conversación')
    query = db.query(CaseAttachment.id, CaseAttachment.ticket_id, CaseAttachment.message_id,
                     CaseAttachment.filename, CaseAttachment.content_type).join(
        SupportTicket, SupportTicket.id == CaseAttachment.ticket_id
    ).join(Message, Message.id == CaseAttachment.message_id).filter(
        SupportTicket.conversation_id == conversation_id,
        Message.conversation_id == conversation_id,
        Message.direction == 'inbound',
        CaseAttachment.size_bytes > 0,
        CaseAttachment.content_type.in_(['image/jpeg', 'image/png', 'image/webp', 'image/gif'])
    )
    if allowed is not None:
        query = query.filter(SupportTicket.company_id.in_(allowed))
    return [dict(id=r.id, ticket_id=r.ticket_id, message_id=r.message_id,
                 filename=r.filename, content_type=r.content_type)
            for r in query.order_by(CaseAttachment.id).all()]


@router.get('/tickets/{ticket_id}/adjuntos')
def list_attachments(ticket_id: int, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _check_photo_ticket(db, _, _ticket_or_404(ticket_id, db))
    rows = db.query(CaseAttachment).filter(CaseAttachment.ticket_id == ticket_id).order_by(CaseAttachment.created_at.asc()).all()
    return [{'id': r.id, 'message_id': r.message_id, 'filename': r.filename, 'content_type': r.content_type, 'size_bytes': r.size_bytes, 'source': r.source, 'uploaded_by': r.uploaded_by, 'created_at': r.created_at} for r in rows]


@router.post('/tickets/{ticket_id}/adjuntos')
async def upload_attachment(ticket_id: int, file: UploadFile = File(...), message_id: int | None = None, operator: User = Depends(require_operator), db: Session = Depends(get_db)):
    ticket = _ticket_or_404(ticket_id, db)
    data = await file.read(MAX_ATTACHMENT_BYTES + 1)
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(status_code=413, detail='El archivo excede 15 MB')
    if message_id:
        message = db.get(Message, message_id)
        if not message or message.conversation_id != ticket.conversation_id:
            raise HTTPException(status_code=422, detail='El mensaje no pertenece a este caso')
    row = CaseAttachment(ticket_id=ticket.id, message_id=message_id, filename=(file.filename or 'archivo')[:255], content_type=(file.content_type or 'application/octet-stream')[:120], size_bytes=len(data), data=data, source='dashboard', uploaded_by=operator.username)
    db.add(row); db.commit(); db.refresh(row)
    return {'status': 'ok', 'id': row.id, 'filename': row.filename, 'size_bytes': row.size_bytes}


@router.get('/tickets/{ticket_id}/adjuntos/{attachment_id}')
def download_attachment(ticket_id: int, attachment_id: int, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _check_photo_ticket(db, _, _ticket_or_404(ticket_id, db))
    row = db.query(CaseAttachment).filter(CaseAttachment.id == attachment_id, CaseAttachment.ticket_id == ticket_id).first()
    if not row:
        raise HTTPException(status_code=404, detail='Adjunto no encontrado')
    return Response(row.data, media_type=row.content_type, headers={'Content-Disposition': f'attachment; filename="{row.filename}"'})


@router.get('/tickets/{ticket_id}/chat.pdf')
def ticket_chat_pdf(ticket_id: int, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ticket = _ticket_or_404(ticket_id, db)
    company, store, conversation = _ticket_context(ticket, db)
    code = ticket_code(ticket, company, store)
    data = build_chat_pdf(db, ticket=ticket, company=company, store=store, conversation=conversation, code=code)
    return Response(data, media_type='application/pdf', headers={'Content-Disposition': f'attachment; filename="{code}-chat-completo.pdf"'})


@router.get('/tickets/{ticket_id}/resumen.pdf')
def ticket_summary_pdf(ticket_id: int, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ticket = _ticket_or_404(ticket_id, db)
    company, store, conversation = _ticket_context(ticket, db)
    code = ticket_code(ticket, company, store)
    data = build_summary_pdf(db, ticket=ticket, company=company, store=store, conversation=conversation, code=code)
    return Response(data, media_type='application/pdf', headers={'Content-Disposition': f'attachment; filename="{code}-resumen.pdf"'})


@router.get('/tickets/{ticket_id}/expediente.zip')
def ticket_archive(ticket_id: int, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ticket = _ticket_or_404(ticket_id, db)
    company, store, conversation = _ticket_context(ticket, db)
    code = ticket_code(ticket, company, store)
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr(f'{code}-chat-completo.pdf', build_chat_pdf(db, ticket=ticket, company=company, store=store, conversation=conversation, code=code))
        z.writestr(f'{code}-resumen.pdf', build_summary_pdf(db, ticket=ticket, company=company, store=store, conversation=conversation, code=code))
        rows = db.query(CaseAttachment).filter(CaseAttachment.ticket_id == ticket.id).order_by(CaseAttachment.id.asc()).all()
        for row in rows:
            safe = row.filename.replace('/', '_').replace('\\', '_')
            z.writestr(f'adjuntos/{row.id:04d}-{safe}', row.data)
    return Response(out.getvalue(), media_type='application/zip', headers={'Content-Disposition': f'attachment; filename="{code}-expediente.zip"'})


@router.get('/admin-ai/status')
def ai_status(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _ai_viewer(user)
    status = _scoped_learning_status(db, user)
    rows = _scoped_learning_query(db, user).order_by(AILearningPoint.id.desc()).limit(30).all()
    status['recent_points'] = [
        {'id': r.id, 'company_id': r.company_id, 'ticket_id': r.ticket_id, 'problem': r.problem, 'solution': r.solution, 'confidence': r.confidence, 'status': r.status}
        for r in rows
    ]
    status['viewer_role'] = user.role
    status['can_approve'] = user.role in {'admin', 'gerente'}
    status['can_edit'] = user.role == 'admin'
    status['can_reject'] = user.role == 'admin'
    status['can_delete'] = user.role == 'admin'
    status['can_train'] = user.role == 'admin'
    return status


@router.patch('/admin-ai/learning/{point_id}')
def update_learning(point_id: int, data: LearningDecision, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _ai_viewer(user)
    row = db.get(AILearningPoint, point_id)
    if not row:
        raise HTTPException(status_code=404, detail='Punto de aprendizaje no encontrado')
    if user.role == 'gerente':
        if not can_access_company(db, user, row.company_id):
            raise HTTPException(status_code=403, detail='No tienes acceso a la empresa de este aprendizaje')
        if data.status != 'approved' or data.problem is not None or data.solution is not None or data.confidence is not None:
            raise HTTPException(status_code=403, detail='El gerente solo puede aprobar aprendizajes; no puede editarlos, rechazarlos ni eliminarlos')
        row.status = 'approved'
        row.approved_by = user.username
        db.commit()
        return {
            'status': 'ok',
            'point_id': row.id,
            'learning_status': row.status,
            'approved_by': row.approved_by,
            'viewer_role': user.role,
        }

    _primary_admin(user)
    row.status = data.status
    if data.problem is not None:
        row.problem = data.problem.strip()
    if data.solution is not None:
        row.solution = data.solution.strip()
    if data.confidence is not None:
        row.confidence = data.confidence
    if not str(row.problem or '').strip() or not str(row.solution or '').strip():
        raise HTTPException(status_code=422, detail='Problema y solución no pueden quedar vacíos')
    row.approved_by = user.username if data.status == 'approved' else None
    db.commit()
    return {
        'status': 'ok',
        'point_id': row.id,
        'learning_status': row.status,
        'problem': row.problem,
        'solution': row.solution,
        'confidence': row.confidence,
    }


@router.delete('/admin-ai/learning/{point_id}')
def delete_learning(point_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    _primary_admin(admin)
    row = db.get(AILearningPoint, point_id)
    if not row:
        raise HTTPException(status_code=404, detail='Punto de aprendizaje no encontrado')
    deleted = {'id': row.id, 'status': row.status, 'problem': row.problem, 'ticket_id': row.ticket_id, 'company_id': row.company_id}
    db.delete(row)
    db.commit()
    return {'status': 'deleted', 'learning_point': deleted}


@router.post('/admin-ai/chat')
def ai_chat(data: AIChatRequest, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    _primary_admin(admin)
    try:
        result = admin_chat(db, username=admin.username, message=data.message, company_id=data.company_id)
        db.commit()
        return result
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=502, detail=f'No se pudo consultar la IA: {str(exc)[:300]}')


@router.get('/admin-ai/chat')
def ai_chat_history(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    _primary_admin(admin)
    rows = db.query(AIAdminMessage).filter(AIAdminMessage.username == admin.username).order_by(AIAdminMessage.id.desc()).limit(80).all()
    return [{'id': r.id, 'role': r.role, 'body': r.body, 'created_at': r.created_at} for r in reversed(rows)]
