import re
import smtplib
from html import escape
from email.message import EmailMessage
from email.utils import formataddr
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from sqlalchemy.exc import IntegrityError

from sqlalchemy.orm import Session

from ..config import settings
from ..models import AuditLog, Company, Conversation, Store, SupportEmailRecipient, SupportTicket, SupportTicketReference, Message
from .notifications import emit_notification


def _company_ticket_code(company: Company | None) -> str:
    if not company:
        return 'EDM'
    text = f'{company.company_key} {company.name}'.lower()
    if 'coppel' in text or 'cpp' in text:
        return 'CPP'
    if 'iqos' in text or 'pmi' in text or 'philip morris' in text:
        return 'PMI'
    clean = re.sub(r'[^A-Z0-9]', '', (company.company_key or company.name or 'EDM').upper())
    return (clean[:3] or 'EDM')


def _store_ticket_code(store: Store | None) -> str:
    if not store:
        return 'SIN-TIENDA'
    digits = re.findall(r'\d+', store.name or '')
    if digits:
        return digits[0]
    clean = re.sub(r'[^A-Z0-9]', '-', (store.name or '').upper()).strip('-')
    clean = re.sub(r'-+', '-', clean)
    return clean[:18] or 'SIN-TIENDA'


def ticket_code(ticket: SupportTicket, company: Company | None = None, store: Store | None = None) -> str:
    reference = getattr(ticket, 'public_reference', None)
    if reference:
        return reference.code
    opened = ticket.opened_at or datetime.utcnow()
    return f'EDM-{_company_ticket_code(company)}-{opened:%Y%m%d}-{_store_ticket_code(store)}-{ticket.id:06d}'


def _short_brand(company):
    text = f'{company.company_key} {company.name}'.lower() if company else ''
    if 'coppel' in text:
        return 'COPPEL'
    if 'iqos' in text or 'seven-cck' in text:
        return 'IQOS'
    if not company or company.company_key == 'SM':
        return 'SM'
    return re.sub(r'[^A-Z0-9]', '', company.name.upper())[:24] or 'SM'


def _contact_suffix(db, conversation):
    # Never use a store number, name, or hashed Android identity as a phone.
    rows = db.query(Message).filter_by(conversation_id=conversation.id,direction='inbound').order_by(Message.id.desc()).limit(20).all()
    for row in rows:
        payload = row.raw_payload or {}
        value = str(payload.get('sender_display') or '')
        if not value and re.fullmatch(r'\+?\d{10,15}', str(row.sender or '')):
            value = row.sender
        if re.fullmatch(r'\+?[0-9 ()-]+', value):
            digits = re.sub(r'\D','',value)
            if 10 <= len(digits) <= 15:
                return digits[-4:]
    if re.fullmatch(r'\+?\d{10,15}', str(conversation.wa_user_id or '')):
        return conversation.wa_user_id[-4:]
    return None


def assign_short_reference(db, ticket, company, conversation):
    if ticket.public_reference:
        return ticket.public_reference.code
    opened = ticket.opened_at or datetime.utcnow()
    if opened.tzinfo is None:
        opened = opened.replace(tzinfo=timezone.utc)
    date = opened.astimezone(ZoneInfo('America/Mexico_City')).strftime('%Y%m%d')
    suffix = _contact_suffix(db, conversation) or f'SN{ticket.id}'
    base = f'{_short_brand(company)}-{date}-{suffix}'
    for index in range(1, 10000):
        code = base if index == 1 else f'{base}-{index:02d}'
        try:
            with db.begin_nested():
                row = SupportTicketReference(ticket_id=ticket.id,code=code)
                db.add(row)
                db.flush()
            ticket.public_reference = row
            return code
        except IntegrityError:
            existing=db.get(SupportTicketReference,ticket.id)
            if existing:
                ticket.public_reference=existing
                return existing.code
    raise RuntimeError('No se pudo reservar folio de ticket')



def _ticket_code(ticket: SupportTicket, company: Company | None = None, store: Store | None = None) -> str:
    return ticket_code(ticket, company, store)


def ticket_tracking(db: Session, ticket: SupportTicket) -> dict:
    rows = db.query(AuditLog).filter(
        AuditLog.entity == 'support_ticket',
        AuditLog.entity_id == str(ticket.id),
        AuditLog.action == 'ticket_followup',
    ).order_by(AuditLog.id.desc()).limit(1).all()
    latest = rows[0] if rows else None
    details = latest.details if latest and isinstance(latest.details, dict) else {}
    if ticket.status == 'closed':
        default_status = 'Cerrado'
        default_message = 'La atención de este ticket fue cerrada. Si el problema continúa, indícalo para retomar la revisión.'
    else:
        default_status = 'En atención'
        default_message = 'Tu caso está siendo atendido por nuestro equipo. Puedes consultar este ticket nuevamente para conocer cualquier actualización.'
    return {
        'status_label': str(details.get('status_label') or default_status),
        'message': str(details.get('message') or default_message),
        'updated_at': latest.created_at if latest else (ticket.closed_at or ticket.opened_at),
        'updated_by': latest.username if latest else None,
    }


def add_ticket_followup(db: Session, *, ticket: SupportTicket, username: str, message: str, status_label: str = 'En atención') -> AuditLog:
    row = AuditLog(
        username=username,
        action='ticket_followup',
        entity='support_ticket',
        entity_id=str(ticket.id),
        details={
            'status_label': (status_label or 'En atención')[:80],
            'message': message.strip()[:2000],
        },
    )
    db.add(row)
    return row


def smtp_status() -> dict:
    sender = (settings.smtp_from_email or settings.smtp_username or '').strip()
    missing = []
    if not settings.smtp_host:
        missing.append('SMTP_HOST')
    if not sender:
        missing.append('SMTP_FROM_EMAIL/SMTP_USERNAME')
    if settings.smtp_username and not settings.smtp_password:
        missing.append('SMTP_PASSWORD')
    return {
        'ready': not missing,
        'missing': missing,
        'host_configured': bool(settings.smtp_host),
        'port': settings.smtp_port,
        'username_configured': bool(settings.smtp_username),
        'password_configured': bool(settings.smtp_password),
        'from_email_configured': bool(settings.smtp_from_email),
        'sender': sender,
        'use_tls': settings.smtp_use_tls,
        'use_ssl': settings.smtp_use_ssl,
    }


def _smtp_ready() -> bool:
    return bool(smtp_status()['ready'])


def _send_email(subject: str, body: str, recipients: list[str], html_body: str | None = None) -> tuple[bool, str]:
    recipients = sorted({str(x).strip() for x in recipients if str(x).strip()})
    if not recipients:
        return False, 'sin_destinatarios'
    status = smtp_status()
    if not status['ready']:
        return False, 'smtp_no_configurado: faltan ' + ', '.join(status['missing'])
    sender = status['sender']
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = formataddr((settings.smtp_from_name, sender))
    msg['To'] = ', '.join(recipients)
    msg.set_content(body)
    if html_body:
        msg.add_alternative(html_body, subtype='html')
    try:
        smtp_class = smtplib.SMTP_SSL if settings.smtp_use_ssl else smtplib.SMTP
        with smtp_class(settings.smtp_host, settings.smtp_port, timeout=20) as smtp:
            if settings.smtp_use_tls and not settings.smtp_use_ssl:
                smtp.ehlo()
                smtp.starttls()
                smtp.ehlo()
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password)
            smtp.send_message(msg)
        return True, 'sent'
    except Exception as exc:
        return False, str(exc)[:500]


def _recipient_emails(db: Session, company_id: int) -> list[str]:
    rows = db.query(SupportEmailRecipient).filter(
        SupportEmailRecipient.company_id == company_id,
        SupportEmailRecipient.is_active.is_(True),
    ).all()
    return [row.email for row in rows]


def _ticket_email_html(ticket: SupportTicket, company: Company, store: Store | None, conversation: Conversation, event: str) -> str:
    code = escape(ticket_code(ticket, company, store))
    company_name = escape(company.name or 'Empresa sin identificar')
    store_name = escape(store.name if store else 'Tienda sin identificar')
    contact = escape(conversation.wa_user_id or 'Sin contacto')
    description = escape(ticket.description or 'Sin descripción').replace('\n', '<br>')
    is_closed = event == 'closed'
    status_label = 'Cerrado' if is_closed else 'Abierto'
    status_bg = '#dff3e4' if is_closed else '#f8dda0'
    status_fg = '#226b3a' if is_closed else '#7a5210'
    detail_title = 'Resultado del cierre' if is_closed else 'Descripción inicial'
    detail_value = escape(ticket.close_result or ticket.description or 'Sin detalle').replace('\n', '<br>') if is_closed else description
    closed_by = escape(ticket.closed_by or 'sistema') if is_closed else ''
    extra_closed = f'''
      <tr><td style="padding:12px 0 4px;color:#6b7280;font-size:14px;">Cerrado por</td><td style="padding:12px 0 4px;text-align:right;font-size:15px;color:#111827;font-weight:600;">{closed_by}</td></tr>
    ''' if is_closed else ''
    return f'''<!doctype html>
<html>
  <body style="margin:0;padding:24px;background:#f6f7f9;font-family:Arial,Helvetica,sans-serif;color:#202124;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
      <tr>
        <td align="center">
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:560px;background:#ffffff;border:1px solid #e5e7eb;border-radius:16px;overflow:hidden;">
            <tr>
              <td style="padding:28px 28px 18px;">
                <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                  <tr>
                    <td>
                      <div style="font-size:14px;color:#5f6368;margin-bottom:6px;">Ticket de soporte</div>
                      <div style="font-size:18px;font-weight:700;color:#111827;letter-spacing:.1px;">{code}</div>
                    </td>
                    <td align="right" valign="top">
                      <span style="display:inline-block;background:{status_bg};color:{status_fg};font-size:14px;font-weight:600;padding:7px 16px;border-radius:999px;">{status_label}</span>
                    </td>
                  </tr>
                </table>
                <div style="height:1px;background:#e5e7eb;margin:22px 0 10px;"></div>
                <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                  <tr><td style="padding:10px 0;color:#6b7280;font-size:15px;">🏬&nbsp; Empresa</td><td style="padding:10px 0;text-align:right;font-size:16px;color:#111827;font-weight:600;">{company_name}</td></tr>
                  <tr><td style="padding:10px 0;color:#6b7280;font-size:15px;">📍&nbsp; Tienda</td><td style="padding:10px 0;text-align:right;font-size:16px;color:#111827;font-weight:600;">{store_name}</td></tr>
                  <tr><td style="padding:10px 0;color:#6b7280;font-size:15px;">☎&nbsp; Contacto</td><td style="padding:10px 0;text-align:right;font-size:16px;color:#1769aa;font-weight:600;">{contact}</td></tr>
                  {extra_closed}
                </table>
                <div style="height:1px;background:#e5e7eb;margin:10px 0 18px;"></div>
                <div style="font-size:14px;color:#5f6368;margin-bottom:8px;">{detail_title}</div>
                <div style="font-size:16px;line-height:1.55;color:#111827;">{detail_value}</div>
                <div style="margin-top:22px;background:#f7f7f7;border-radius:12px;padding:14px 16px;color:#5f6368;font-size:14px;line-height:1.45;">ⓘ&nbsp; Este caso puede revisarse desde el dashboard de Phygital Bot.</div>
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
  </body>
</html>'''


def _ticket_message(ticket: SupportTicket, company: Company, store: Store | None, conversation: Conversation, event: str) -> tuple[str, str, str]:
    code = ticket_code(ticket, company, store)
    store_name = store.name if store else 'Tienda sin identificar'
    if event == 'closed':
        subject = f'[{code}] Caso cerrado - {company.name} / {store_name}'
        body = (
            f'Ticket: {code}\nEstado: CERRADO\nEmpresa: {company.name}\nTienda: {store_name}\n'
            f'Contacto: {conversation.wa_user_id}\nResultado: {ticket.close_result or "cerrado"}\n'
            f'Cerrado por: {ticket.closed_by or "sistema"}\nDescripción: {ticket.description}\n'
        )
    else:
        subject = f'[{code}] Nueva incidencia - {company.name} / {store_name}'
        body = (
            f'Ticket: {code}\nEstado: ABIERTO\nEmpresa: {company.name}\nTienda: {store_name}\n'
            f'Contacto: {conversation.wa_user_id}\nDescripción inicial: {ticket.description}\n'
            'El caso puede revisarse desde el dashboard de Phygital Bot.\n'
        )
    return subject, body, _ticket_email_html(ticket, company, store, conversation, event)


def notify_ticket(db: Session, ticket: SupportTicket, company: Company, store: Store | None, conversation: Conversation, event: str) -> None:
    code = ticket_code(ticket, company, store)
    store_name = store.name if store else 'Tienda sin identificar'
    if event == 'closed':
        title = f'{code} cerrado - {store_name}'
        body = f'{company.name}: caso cerrado ({ticket.close_result or "cerrado"}).'
        event_type = 'ticket_closed'
    else:
        title = f'{code} abierto - {store_name}'
        body = f'{company.name}: nueva incidencia identificada.'
        event_type = 'ticket_opened'
    details = {
        'ticket_id': ticket.id,
        'ticket_code': code,
        'company_id': company.id,
        'company': company.name,
        'store_id': store.id if store else None,
        'store': store_name,
        'conversation_id': conversation.id,
        'status': ticket.status,
    }
    for audience in ('admin', 'operator', 'reader'):
        emit_notification(
            db,
            audience=audience,
            event_type=event_type,
            title=title,
            body=body,
            event_key=f'ticket:{ticket.id}:{audience}:{event}:{ticket.opened_at.isoformat() if ticket.opened_at else "0"}',
            details=details,
        )
    subject, email_body, email_html = _ticket_message(ticket, company, store, conversation, event)
    sent, result = _send_email(subject, email_body, _recipient_emails(db, company.id), html_body=email_html)
    db.add(AuditLog(
        action='ticket_email_sent' if sent else 'ticket_email_not_sent',
        entity='support_ticket',
        entity_id=str(ticket.id),
        details={'event': event, 'result': result, 'company': company.company_key},
    ))


def ensure_ticket(db: Session, *, company: Company, store: Store | None, conversation: Conversation, description: str) -> SupportTicket:
    ticket = db.query(SupportTicket).filter(SupportTicket.conversation_id == conversation.id).first()
    if ticket:
        if ticket.status == 'closed':
            ticket.status = 'open'
            ticket.opened_at = datetime.utcnow()
            ticket.closed_at = None
            ticket.closed_by = None
            ticket.close_result = None
            ticket.description = description[:4000]
            notify_ticket(db, ticket, company, store, conversation, 'opened')
        if store and ticket.store_id != store.id:
            ticket.store_id = store.id
        return ticket
    ticket = SupportTicket(
        company_id=company.id,
        store_id=store.id if store else None,
        conversation_id=conversation.id,
        status='open',
        subject='Incidencia de soporte',
        description=description[:4000],
    )
    db.add(ticket)
    db.flush()
    assign_short_reference(db,ticket,company,conversation)
    db.add(AuditLog(action='ticket_opened', entity='support_ticket', entity_id=str(ticket.id), details={
        'company': company.company_key,
        'store': store.name if store else None,
        'conversation_id': conversation.id,
    }))
    notify_ticket(db, ticket, company, store, conversation, 'opened')
    return ticket


def close_ticket(db: Session, *, conversation: Conversation, username: str, result: str) -> SupportTicket | None:
    ticket = db.query(SupportTicket).filter(SupportTicket.conversation_id == conversation.id).first()
    if not ticket or ticket.status == 'closed':
        return ticket
    company = db.get(Company, ticket.company_id)
    store = db.get(Store, ticket.store_id) if ticket.store_id else None
    ticket.status = 'closed'
    ticket.closed_at = datetime.utcnow()
    ticket.closed_by = username
    # support_tickets.close_result is VARCHAR(30). Long human-readable reasons
    # used by the WhatsApp image flow previously caused PostgreSQL
    # StringDataRightTruncation and the whole inbound request returned HTTP 500.
    # Keep the full reason in AuditLog and store only a compact DB-safe value.
    normalized_result = str(result or '').strip()
    ticket.close_result = normalized_result[:30]
    db.add(AuditLog(username=username, action='ticket_closed', entity='support_ticket', entity_id=str(ticket.id), details={'result': normalized_result}))

    # Closing the ticket is the primary operation. Dashboard notifications are
    # secondary and must never abort the WhatsApp request. Previously an error in
    # notify_ticket() propagated as HTTP 500, which rolled the transaction back
    # and left the ticket visually ABIERTO even though option 1 was correct.
    if company:
        try:
            with db.begin_nested():
                notify_ticket(db, ticket, company, store, conversation, 'closed')
                db.flush()
        except Exception as exc:
            db.add(AuditLog(
                username=username,
                action='ticket_close_notification_error',
                entity='support_ticket',
                entity_id=str(ticket.id),
                details={
                    'error_type': type(exc).__name__,
                    'error': str(exc)[:1000],
                    'non_blocking': True,
                    'isolated_by_savepoint': True,
                },
            ))
    return ticket


def ticket_dict(ticket: SupportTicket, company: Company | None, store: Store | None, db: Session | None = None) -> dict:
    data = {
        'id': ticket.id,
        'code': ticket_code(ticket, company, store),
        'company_id': ticket.company_id,
        'company_name': company.name if company else 'Sin empresa',
        'store_id': ticket.store_id,
        'store_name': store.name if store else 'Tienda sin identificar',
        'conversation_id': ticket.conversation_id,
        'status': ticket.status,
        'subject': ticket.subject,
        'description': ticket.description,
        'opened_at': ticket.opened_at,
        'closed_at': ticket.closed_at,
        'closed_by': ticket.closed_by,
        'close_result': ticket.close_result,
    }
    if db is not None:
        data['tracking'] = ticket_tracking(db, ticket)
    return data
