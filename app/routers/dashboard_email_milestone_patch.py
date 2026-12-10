import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth import get_current_user, require_operator
from ..database import get_db
from ..models import AuditLog, Conversation, Message, SupportTicket, User
from ..services import case_report_runtime_patch  # noqa: F401
from . import dashboard_image_gallery_patch, image_evidence_listo_patch, image_evidence_patch

router = APIRouter(tags=['dashboard-ui-email-milestone'])
router.include_router(image_evidence_listo_patch.router)
router.include_router(image_evidence_patch.router)
UI_VERSION = '2026.12.10-192'
DIAGNOSTICS_BASE_URL = 'https://whatsapp-bot-backend-142e.onrender.com'


class MobileBridgeDiagnostic(BaseModel):
    event_time_ms: int | None = None
    device_id: str = ''
    app_version: str = ''
    build_code: int | None = None
    stage: str = ''
    detail: str = ''
    package_name: str = ''
    conversation: str = ''
    text: str = ''
    can_reply: bool | None = None
    request_url: str = ''
    whatsapp_enabled: bool | None = None
    whatsapp_business_enabled: bool | None = None
    selected_store_ids: list[str] = []


def _require_admin(user: User) -> None:
    if str(user.role or '').strip().lower() != 'admin':
        raise HTTPException(status_code=403, detail='Solo el administrador puede ver el diagnóstico integral')


def _diagnostic_url(detail: str, explicit: str = '') -> str:
    if explicit:
        return explicit[:1200]
    match = re.search(r'URL=([^|\\s]+)', str(detail or ''))
    return match.group(1)[:1200] if match else ''


def _utc_iso(value) -> str | None:
    if not value:
        return None
    # Database timestamps are written with datetime.utcnow() and are therefore
    # UTC even though the SQLAlchemy columns are timezone-naive. Add the explicit
    # UTC suffix so the browser can convert them to the viewer's local timezone.
    return value.isoformat() + 'Z'


@router.post('/api/local-bridge/diagnostics')
def receive_mobile_bridge_diagnostic(
    data: MobileBridgeDiagnostic,
    operator: User = Depends(require_operator),
    db: Session = Depends(get_db),
):
    details = {
        'event_time_ms': data.event_time_ms,
        'device_id': data.device_id[:160],
        'app_version': data.app_version[:40],
        'build_code': data.build_code,
        'stage': data.stage[:80],
        'detail': data.detail[:4000],
        'package_name': data.package_name[:160],
        'conversation': data.conversation[:240],
        'text': data.text[:2000],
        'can_reply': data.can_reply,
        'request_url': _diagnostic_url(data.detail, data.request_url),
        'whatsapp_enabled': data.whatsapp_enabled,
        'whatsapp_business_enabled': data.whatsapp_business_enabled,
        'selected_store_ids': [str(x)[:40] for x in (data.selected_store_ids or [])][:50],
    }
    db.add(AuditLog(
        username=f'bridge:{operator.username}',
        action='mobile_bridge_diagnostic',
        entity='android_bridge',
        entity_id=(data.device_id or 'unknown')[:80],
        details=details,
    ))
    db.commit()
    return {'status': 'ok'}


@router.get('/api/admin/diagnostics')
def admin_diagnostics(
    limit: int = 300,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    limit = max(20, min(int(limit or 300), 1000))

    diag_rows = db.query(AuditLog).filter(
        AuditLog.action == 'mobile_bridge_diagnostic'
    ).order_by(AuditLog.id.desc()).limit(limit).all()

    messages = db.query(Message).order_by(Message.id.desc()).limit(min(limit, 500)).all()
    conversation_ids = sorted({m.conversation_id for m in messages if m.conversation_id})
    conversations = {
        row.id: row for row in (
            db.query(Conversation).filter(Conversation.id.in_(conversation_ids)).all()
            if conversation_ids else []
        )
    }
    tickets = {
        row.conversation_id: row for row in (
            db.query(SupportTicket).filter(SupportTicket.conversation_id.in_(conversation_ids)).all()
            if conversation_ids else []
        )
    }

    error_rows = db.query(AuditLog).filter(
        AuditLog.action.like('%error%')
    ).order_by(AuditLog.id.desc()).limit(min(limit, 300)).all()

    route_rows = db.query(AuditLog).filter(
        AuditLog.action == 'flow_route_trace'
    ).order_by(AuditLog.id.desc()).limit(min(limit, 700)).all()

    diagnostics = []
    for row in diag_rows:
        details = dict(row.details or {})
        diagnostics.append({
            'id': row.id,
            'created_at': _utc_iso(row.created_at),
            'username': row.username,
            **details,
        })

    message_rows = []
    for row in messages:
        conv = conversations.get(row.conversation_id)
        ticket = tickets.get(row.conversation_id)
        raw = dict(row.raw_payload or {}) if isinstance(row.raw_payload, dict) else {}
        message_rows.append({
            'id': row.id,
            'created_at': _utc_iso(row.created_at),
            'conversation_id': row.conversation_id,
            'conversation_status': conv.status if conv else None,
            'conversation_state': conv.state if conv else None,
            'wa_user_id': conv.wa_user_id if conv else None,
            'ticket_id': ticket.id if ticket else None,
            'ticket_status': ticket.status if ticket else None,
            'direction': row.direction,
            'sender': row.sender,
            'body': row.body,
            'provider_message_id': row.provider_message_id,
            'request_url': DIAGNOSTICS_BASE_URL + '/api/local-bridge/inbound',
            'raw_payload': raw,
        })

    errors = [{
        'id': row.id,
        'created_at': _utc_iso(row.created_at),
        'username': row.username,
        'action': row.action,
        'entity': row.entity,
        'entity_id': row.entity_id,
        'details': row.details or {},
    } for row in error_rows]

    routes = [{
        'id': row.id,
        'created_at': _utc_iso(row.created_at),
        'username': row.username,
        'conversation_id': row.entity_id,
        **(dict(row.details or {}) if isinstance(row.details, dict) else {}),
    } for row in route_rows]

    return {
        'base_url': DIAGNOSTICS_BASE_URL,
        'diagnostics': diagnostics,
        'messages': message_rows,
        'errors': errors,
        'routes': routes,
    }


def _html() -> str:
    html = dashboard_image_gallery_patch._html()
    for old in (
        '2026.09.04-83','2026.09.04-84','2026.09.04-85','2026.09.04-86','2026.09.04-87',
        '2026.09.04-88','2026.09.04-89','2026.09.04-90','2026.09.04-91','2026.09.04-92',
        '2026.09.04-93','2026.09.04-94','2026.09.04-95','2026.09.04-96','2026.09.04-97','2026.09.04-98','2026.09.04-99','2026.09.04-100','2026.09.04-101','2026.09.04-102','2026.09.04-103','2026.09.04-104','2026.09.04-105','2026.09.04-106','2026.09.04-107',
    ):
        html = html.replace(f'UI {old}', f'UI {UI_VERSION}')
        html = html.replace(f'/dashboard.js?v={old}', f'/dashboard.js?v={UI_VERSION}')
    nav_insert = '<button id="navDiagnostics" class="h">🧪 Diagnóstico integral</button>'
    if 'id="navDiagnostics"' not in html:
        if '<button id="logoutBtn">' in html:
            html = html.replace('<button id="logoutBtn">', nav_insert + '<button id="logoutBtn">', 1)
        else:
            html = html.replace('</aside>', nav_insert + '</aside>', 1)
    html = html.replace(
        '</style></head>',
        '''<style>
.diag-admin-grid{display:grid;grid-template-columns:repeat(4,minmax(150px,1fr));gap:10px;margin:12px 0}.diag-event{border:1px solid rgba(76,182,255,.3);border-radius:12px;padding:12px;margin:9px 0;background:rgba(4,15,28,.72)}.diag-event.error{border-color:#ff7474}.diag-event.discarded{border-color:#f0b562}.diag-event.ok{border-color:#79f0b3}.diag-head{display:flex;gap:8px;align-items:center;justify-content:space-between;flex-wrap:wrap}.diag-stage{font-weight:700}.diag-url{font-family:ui-monospace,Consolas,monospace;font-size:11px;word-break:break-all;padding:7px;border-radius:7px;background:rgba(76,182,255,.08);margin-top:6px}.diag-text{white-space:pre-wrap;word-break:break-word}.diag-raw{white-space:pre-wrap;word-break:break-word;font:11px ui-monospace,Consolas,monospace;max-height:300px;overflow:auto}.diag-tabs{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}.diag-tabs button{width:auto}.diag-filter{display:grid;grid-template-columns:1fr 180px auto;gap:8px;align-items:end}.diag-count{font-size:24px;font-weight:800}.diag-label{font-size:11px;opacity:.72}@media(max-width:850px){.diag-admin-grid{grid-template-columns:1fr 1fr}.diag-filter{grid-template-columns:1fr}}
</style></head>''',
        1,
    )
    html = html.replace('</head>', '''<style>
/* UI185 approved layout: preserve original palette and real controls. */
#app.phygital-role-shell{grid-template-columns:226px minmax(0,1fr)}
.ps-side{scrollbar-width:thin;scrollbar-color:#21415e #071629}
.ps-side .nav{gap:4px!important;align-content:start}
.ps-side .nav:before{content:'OPERACIÓN';font-size:11px;letter-spacing:1.4px;color:#8eacc8;order:-12;padding:15px 10px 7px}
.ps-side .nav button#navGeneral{order:-10;font-weight:650!important}
.ps-side .nav button#navHelp{order:7;margin-top:0!important}
.ps-side .nav button#navUsers{order:12;margin-top:0!important}
.ps-side .nav button#navAINeural{order:13}
.ps-side .nav button#navAppearance{order:14}
.ps-side .nav button#navActivity{order:15}
.ps-side .nav button#navDiagnostics{order:16}
.home185-nav-label{display:none;order:11;padding:19px 10px 7px;font-size:11px;letter-spacing:1.4px;color:#8eacc8}
.ps-side .nav:has(#navUsers:not(.h):not(.ps-permission-hidden),#navAINeural:not(.h):not(.ps-permission-hidden),#navAppearance:not(.h):not(.ps-permission-hidden),#navDiagnostics:not(.h):not(.ps-permission-hidden)) .home185-nav-label{display:block}
.ps-side .nav button.ps-active{box-shadow:inset 3px 0 #2196ff!important}
#home185NavBadge{margin-left:auto;background:#f2b940;color:#071629;border-radius:7px;padding:2px 7px;font-size:11px;font-weight:800}
#home185TopStatus,#home185Bell{display:none}
.ps-main:has(#phygitalHome185) #home185TopStatus,.ps-main:has(#phygitalHome185) #home185Bell{display:inline-flex;align-items:center;gap:5px}
.ps-main:has(#phygitalHome185)>.ps-topbar .ps-profile>span{display:none}
.ps-main:has(#phygitalHome185)>.ps-topbar{gap:14px;margin-bottom:23px;align-items:center;min-height:45px}
.ps-main:has(#phygitalHome185)>:not(.ps-topbar):not(#content):not(#globalMsg){display:none!important}
.ps-main:has(#phygitalHome185) #content.card{padding:0!important;margin:0!important;border:0!important;background:transparent!important;box-shadow:none!important;min-height:0}
#dashOverview{display:none!important}
#phygitalHome185{color:var(--ps-text,#eef6ff);display:grid;gap:20px;min-width:0}
.home185-kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px}
#content .home185-kpi,.home185-panel{background:linear-gradient(145deg,#102c48,#0a1e33)!important;border:1px solid #214664!important;border-radius:14px!important;box-shadow:none!important}
#content .home185-kpi{display:flex;flex-direction:column;align-items:flex-start;text-align:left;gap:5px;padding:19px 20px;width:100%;margin:0!important;color:#eef6ff;min-height:145px;white-space:normal}
#content .home185-kpi:hover{border-color:#2196ff!important;filter:brightness(1.08)}
.home185-kpi .home185-icon{font-size:23px;line-height:1.2}
.home185-kpi strong{font-size:32px;font-weight:800;line-height:1.1}
.home185-kpi b{font-size:15px;font-weight:700}
.home185-kpi small{font-size:12px;color:#9dbad7;margin-top:3px}
.home185-columns{display:grid;grid-template-columns:minmax(0,1.75fr) minmax(265px,1fr);gap:18px;align-items:stretch}
.home185-panel{padding:23px;min-height:430px;min-width:0;display:flex;flex-direction:column}
.home185-panel h2{font-size:21px!important;margin:0 0 15px!important;font-weight:750;line-height:1.3}
.home185-panel h3{font-size:15px!important;margin:20px 0 14px!important}
.home185-panel-head{display:flex;justify-content:space-between;align-items:center;gap:12px;border-bottom:1px solid #25415c;padding-bottom:13px}
.home185-panel-head h2{margin:0!important}
.home185-pending{white-space:nowrap;font-size:11px;color:#f2b940;background:rgba(242,185,64,.12);padding:7px 9px;border-radius:7px;font-weight:700}
.home185-request{display:grid;grid-template-columns:44px minmax(0,1fr) auto;align-items:center;gap:15px;border-bottom:1px solid #25415c;padding:18px 0}
.home185-avatar{height:44px;width:44px;display:grid;place-items:center;border-radius:50%;background:#12385a;color:#a9d5fa;font-size:14px;font-weight:750}
.home185-request-info{min-width:0;display:grid;gap:5px;overflow-wrap:anywhere}
.home185-request-info strong{font-size:15px}
.home185-issue{font-size:14px;color:#e4edf7}
.home185-request-info small{font-size:12px;color:#8eacc8}
#content .home185-primary{background:#165bcf!important;border:1px solid #248dff!important;color:#fff!important;width:auto!important;margin:0!important;padding:10px 17px;font-weight:700}
.home185-primary:hover{filter:brightness(1.13)}
.home185-service{display:flex;align-items:center;gap:14px;padding:16px 0;border-top:1px solid #25415c}
.home185-status{font-size:12px;white-space:nowrap;padding:7px 10px;border-radius:8px;font-weight:700;line-height:1.3}
.home185-status.on{background:rgba(24,199,136,.12);color:#40dfa5}
.home185-status.off{background:rgba(242,185,64,.10);color:#f2b940}
.home185-dist{margin:0 0 18px}
.home185-dist>div:first-child{display:flex;justify-content:space-between;align-items:center;color:#a6c0d9;font-size:13px;margin-bottom:8px}
.home185-dist b{color:#eef6ff}
.home185-track{height:7px;background:#173650;border-radius:8px;overflow:hidden}
.home185-track i{display:block;height:100%;background:linear-gradient(90deg,#1f91ed,#269eff);border-radius:8px}
.home185-callout{margin-top:auto;background:#102e4a;border:1px solid #1d4263;border-radius:10px;padding:15px;color:#a7c3dd;font-size:13px;line-height:1.6}
.home185-empty,.home185-muted{color:#9db7d1;font-size:14px;padding:25px 0;line-height:1.5}
.home185-panel-footer{margin-top:auto;padding-top:15px}
#content #home185All{background:transparent!important;border:0!important;color:#9dcaff!important;width:auto!important;padding:5px 0!important}
.home185-footer{display:flex;justify-content:space-between;color:#8eacc8;font-size:12px;gap:12px}
#home185Bell{background:#102941!important;border:1px solid #25415c!important;color:#eef6ff!important;padding:7px 12px!important;width:auto!important}
#home185BellCount{color:#f2b940}
@media(min-width:1300px){.home185-kpi strong{font-size:36px}.home185-panel{min-height:510px}}
@media(max-width:1050px){.home185-columns{grid-template-columns:1fr}.home185-panel{min-height:300px}.home185-kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.ps-main:has(#phygitalHome185)>.ps-topbar{flex-wrap:wrap}.home185-panel h2{font-size:19px!important}}
@media(max-width:820px){#app.phygital-role-shell{grid-template-columns:1fr}.ps-side{height:auto}.ps-main:has(#phygitalHome185)>.ps-topbar{align-items:stretch}.home185-kpis{gap:8px}.home185-panel{padding:16px}.home185-kpi{padding:13px!important}.home185-request{grid-template-columns:36px minmax(0,1fr) auto;gap:8px}.home185-avatar{width:36px;height:36px}.home185-primary{padding:8px!important}}
</style></head>''', 1)
    html=html.replace('</head>', '''<style>
.ps-side .nav #navPermissions189{order:12}
#permissions189 .perm189-card{background:var(--ps-panel,#0b1f35);border:1px solid var(--ps-line,#275272);border-radius:14px;padding:18px;margin:14px 0}
.perm189-scroll{overflow:auto;max-width:100%}.perm189-table th,.perm189-table td{text-align:center!important;padding:12px!important;white-space:nowrap}.perm189-table th:first-child,.perm189-table td:first-child{text-align:left!important;white-space:normal;min-width:180px}.perm189-table input[type=checkbox]{width:20px!important;height:20px;accent-color:#18c788;cursor:pointer}.perm189-table button{width:auto!important}.perm189-yes{color:#42d6a0;font-size:20px;font-weight:800}.perm189-no{color:#ff7087;font-size:20px;font-weight:800}.perm189-config{color:#ffd166;font-size:12px}#permissions189 summary{cursor:pointer;padding:12px 0}#permissions189 select{max-width:430px}#permissions189 button{width:auto}
</style></head>''', 1)
    html=html.replace('</head>', '''
<style id="case191Style">
.ps-main:has(#case191Workspace){padding:16px 18px 12px!important;min-width:0;box-sizing:border-box}
.ps-main:has(#case191Workspace)>:not(#content):not(#globalMsg){display:none!important}
.ps-main:has(#case191Workspace) #content.card{padding:0!important;margin:0!important;background:transparent!important;border:0!important;box-shadow:none!important;min-height:0!important}
#case191Workspace{--case-bg:#071524;--case-panel:#0d2439;--case-panel2:#102d48;--case-line:#24425e;--case-muted:#91adc7;display:flex;flex-direction:column;gap:12px;height:calc(100dvh - 34px);min-height:480px;min-width:0;font-size:13px;color:#edf6ff}
#case191Workspace *{box-sizing:border-box}
#case191Workspace button,#case191Workspace input,#case191Workspace select,#case191Workspace textarea{font:inherit;min-width:0}
#case191Workspace button{width:auto!important;margin:0!important;box-shadow:none!important}
#case191Workspace h2,#case191Workspace h3{margin:0!important}
#case191Workspace .case191-top{display:flex;align-items:center;justify-content:space-between;gap:12px;flex:none;flex-wrap:wrap}
#case191Workspace .case191-top h2{font-size:22px!important}
#case191Workspace .case191-muted{color:var(--case-muted);font-size:12px}
#case191Workspace .case191-layout{display:grid;flex:1;min-height:0;grid-template-columns:minmax(215px,25%) minmax(0,1fr) minmax(220px,29%);border:1px solid var(--case-line);border-radius:14px;overflow:hidden;background:var(--case-panel);position:relative}
#case191Workspace .case191-layout.case191-hide-right{grid-template-columns:minmax(215px,25%) minmax(0,1fr)}
#case191Workspace .case191-hide-right .case191-right{display:none!important}
#case191Workspace .case191-left,#case191Workspace .case191-center{display:flex;flex-direction:column;min-height:0;min-width:0}
#case191Workspace .case191-left{border-right:1px solid var(--case-line)}
#case191Workspace .case191-left-head{display:grid;gap:10px;padding:14px;border-bottom:1px solid var(--case-line)}
#case191Workspace .case191-left-head h3,#case191Workspace .case191-right-head h3{font-size:15px!important}
#case191Workspace .case191-list{flex:1;min-height:0;overflow:auto;padding:7px;scrollbar-width:thin}
#case191Workspace .case191-contact{display:grid;grid-template-columns:39px minmax(0,1fr);gap:9px;text-align:left;align-items:center;padding:12px 8px!important;width:100%!important;background:transparent!important;border:1px solid transparent!important;border-radius:10px!important;margin:0 0 4px!important}
#case191Workspace .case191-contact.active{background:var(--case-panel2)!important;border-color:#298ce2!important;box-shadow:inset 3px 0 #2196ff!important}
#case191Workspace .case191-contact-text{display:grid;gap:4px;min-width:0}
#case191Workspace .case191-contact-text>*{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#case191Workspace .case191-avatar{background:#19466e;color:#bfe2ff;display:grid;place-items:center;font-size:13px;font-weight:750;width:39px;height:39px;flex-shrink:0;border-radius:50%}
#case191Workspace .case191-contact-text small,#case191Workspace .case191-identity small{font-size:11px;color:var(--case-muted)}
#case191Workspace .case191-contact-text .case191-status{color:#9ed6ff}
#case191Workspace .case191-chat-head{display:flex;align-items:center;gap:9px;padding:12px;border-bottom:1px solid var(--case-line);flex:none}
#case191Workspace .case191-chat-head .case191-identity{min-width:0;display:grid;gap:4px;flex:1}
#case191Workspace .case191-identity strong{font-size:16px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#case191Workspace .case191-icon,#case191Workspace #backChats{font-size:17px!important;padding:7px 10px!important;border-radius:8px!important}
#case191Workspace .case191-chat-status{padding:8px 13px;background:#f2b9400b;color:#9ed6ff;border-bottom:1px solid var(--case-line);font-size:12px}
#case191Workspace #chatBox{flex:1;min-height:0!important;max-height:none!important;height:auto!important;overflow:auto!important;display:flex!important;flex-direction:column;gap:9px;padding:18px 15px!important;margin:0!important;border:0!important;border-radius:0!important;background:radial-gradient(circle at 15% 20%,#19364d45 0,transparent 30%),radial-gradient(circle at 80% 70%,#143e533b 0,transparent 36%),var(--case-bg)!important;scrollbar-width:thin}
#case191Workspace #chatBox .bubble{flex:none;max-width:88%!important;width:fit-content!important;min-width:0!important;align-self:flex-start;background:#132e49!important;border:0!important;border-radius:3px 12px 12px 12px!important;padding:11px 13px!important;margin:0!important;overflow-wrap:anywhere;white-space:pre-wrap;font-size:13px}
#case191Workspace #chatBox .bubble.out{align-self:flex-end;background:#104b3c!important;border-radius:12px 3px 12px 12px!important}
#case191Workspace #chatBox .bubble .muted,#case191Workspace #chatBox .delivery-state{color:#adc7d2!important;font-size:10px;text-align:right}
#case191Workspace .case191-composer{display:flex;align-items:center;gap:9px;padding:11px;border-top:1px solid var(--case-line);flex:none}
#case191Workspace #replyText{flex:1;min-height:44px!important;height:48px!important;max-height:110px;resize:vertical;margin:0!important}
#case191Workspace #sendReply{background:#0b8260!important;border:1px solid #20ad86!important;border-radius:22px!important;padding:10px 13px!important;flex:none}
#case191Workspace .case191-right{min-width:0;min-height:0;overflow:auto;display:flex;flex-direction:column;gap:12px;padding:13px;background:var(--case-panel);border-left:1px solid var(--case-line);scrollbar-width:thin}
#case191Workspace .case191-right-head{position:sticky;top:-13px;display:flex;align-items:center;justify-content:space-between;background:var(--case-panel);z-index:2;padding:6px 0}
#case191Workspace .case191-client,#case191Workspace .case191-tools>div,#case191Workspace .case191-tools>section{border:1px solid var(--case-line)!important;border-radius:11px!important;padding:11px!important;margin:0!important;background:var(--case-panel2)!important;min-width:0}
#case191Workspace .case191-client{display:grid;gap:9px}
#case191Workspace .case191-field{display:grid;gap:3px;overflow-wrap:anywhere}
#case191Workspace .case191-field small{font-size:10px;text-transform:uppercase;color:var(--case-muted)}
#case191Workspace .case191-tools{display:grid;gap:9px;align-content:start;min-width:0}
#case191Workspace .case191-tools .toolbar,#case191Workspace .case191-tools .section-title{display:flex!important;flex-wrap:wrap;align-items:center;gap:7px;min-width:0}
#case191Workspace .case191-tools input,#case191Workspace .case191-tools textarea,#case191Workspace .case191-tools select{width:100%!important;max-width:100%!important;margin:3px 0!important}
#case191Workspace .case191-tools button{max-width:100%;white-space:normal;overflow-wrap:anywhere}
#case191Workspace .case191-tools .case-photo-grid{grid-template-columns:repeat(auto-fit,minmax(85px,1fr))!important}
#case191Workspace .case191-tools .case-photo-item img{height:110px!important}
@media(max-width:1150px){#case191Workspace .case191-layout{grid-template-columns:minmax(170px,24%) minmax(0,1fr) minmax(190px,27%)}#case191Workspace .case191-layout.case191-hide-right{grid-template-columns:minmax(170px,25%) minmax(0,1fr)}}
@media(max-width:1000px){#case191Workspace .case191-layout,#case191Workspace .case191-layout.case191-hide-right{grid-template-columns:minmax(140px,27%) minmax(0,1fr)}#case191Workspace .case191-right{position:absolute;right:0;top:0;bottom:0;width:min(300px,78%);box-shadow:0 8px 25px #0008;z-index:4}}
@media(max-width:540px){#case191Workspace .case191-layout,#case191Workspace .case191-layout.case191-hide-right{grid-template-columns:110px minmax(0,1fr)}#case191Workspace .case191-avatar{display:none}#case191Workspace .case191-contact{grid-template-columns:1fr}#case191Workspace .case191-chat-head,#case191Workspace .case191-left-head{padding:7px}#case191Workspace #chatBox{padding:8px!important}#case191Workspace .case191-composer{padding:6px}#case191Workspace #sendReply{padding:7px!important}}
</style></head>''', 1)
    html = html.replace('</head>', '<style id="history192Style">.history192-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:16px;margin-top:18px}.history192-card{display:flex!important;flex-direction:column;align-items:flex-start;text-align:left;padding:20px!important;gap:9px;border-radius:16px!important;min-height:210px;background:linear-gradient(145deg,#102e49,#0a2036)!important}.history192-card strong{font-size:19px}.history192-avatar{display:grid;place-items:center;width:48px;height:48px;border-radius:13px;background:#194b76;color:#d7eeff;font-weight:750}.history192-count{font-size:32px;font-weight:750;color:#86cdff}.history192-card small{color:#a8c4db}.history192-open{color:#87cfff;font-weight:650;margin-top:auto}.case192-media img{display:block;max-width:100%;max-height:320px;object-fit:contain;border-radius:9px;cursor:pointer}.case192-media button{font-size:12px;padding:5px 8px!important;margin-top:5px!important}.case192-media{margin:8px 0;color:#b8d1e4}.history192-list{display:grid;gap:10px;margin-top:14px}.history192-record{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;padding:14px;border:1px solid #28516f;border-radius:12px;background:#0a2239}.history192-record[hidden]{display:none!important}.history192-record>div:first-child{display:grid;gap:6px;min-width:0;overflow-wrap:anywhere}.history192-record>button,.history192-record .toolbar button{width:auto!important}.history192-record .toolbar{display:flex;gap:6px;flex-wrap:wrap}</style></head>')
    # Normalize inherited version labels and the cache-busting URL after all wrappers.
    html = re.sub(r'UI \d{4}\.\d{2}\.\d{2}-\d+', f'UI {UI_VERSION}', html)
    html = re.sub(r'/dashboard\.js\?v=[\w.\-]+', f'/dashboard.js?v={UI_VERSION}-r2', html)
    html = html.replace('<body>', f'<body data-phygital-ui="{UI_VERSION}">', 1)
    return html


def _js() -> str:
    js = dashboard_image_gallery_patch._js()
    patch = r'''
async function injectMobileSupportAccount97(){
  const root=document.getElementById('content');
  const create=root?.querySelector('#createUserBtn');
  if(!root||!create||root.querySelector('#mobileSupportAccount97, #phygitalWhatsAppWorkspace'))return;
  // Only render inside the user creation form, after a successful existence check.
  const token=localStorage.getItem('phygital_token');
  if(!token)return;
  let rows;
  try{rows=await api('/api/auth/usuarios')}catch(_){return}
  if(!Array.isArray(rows)||rows.some(u=>String(u.username||'').trim().toLowerCase()==='soporte'))return;
  if(token!==localStorage.getItem('phygital_token')||!create.isConnected||root.querySelector('#createUserBtn')!==create||root.querySelector('#mobileSupportAccount97'))return;
  const box=document.createElement('div');box.id='mobileSupportAccount97';box.className='card';box.style.marginBottom='14px';
  box.innerHTML=`<h3>Cuenta Soporte app móvil</h3><div class="muted">Crea la cuenta Soporte con rol de operador para la aplicación móvil.</div><div style="display:grid;grid-template-columns:minmax(160px,1fr) minmax(180px,1fr) auto;gap:8px;align-items:end;margin-top:10px"><label>Usuario<input value="Soporte" disabled></label><label>Contraseña<input id="mobileSupportPass97" type="password" placeholder="Contraseña de Soporte"></label><button type="button" id="mobileSupportActivate97">Crear cuenta Soporte</button></div><div id="mobileSupportStatus97" class="muted" style="margin-top:8px"></div>`;
  create.after(box);
  const button=box.querySelector('#mobileSupportActivate97');
  button.onclick=async()=>{
    const pass=box.querySelector('#mobileSupportPass97').value,status=box.querySelector('#mobileSupportStatus97');
    if(!pass){status.textContent='Escribe la contraseña que usará la app.';return}
    button.disabled=true;
    try{
      const current=await api('/api/auth/usuarios');
      if(!Array.isArray(current))throw Error('No se pudo comprobar si existe la cuenta');
      if(token!==localStorage.getItem('phygital_token')||!box.isConnected)return;
      if(current.some(u=>String(u.username||'').trim().toLowerCase()==='soporte')){box.remove();await users();return}
      // Use the existing create-only user endpoint; never reset an existing password.
      await api('/api/auth/crear-usuario',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'Soporte',password:pass,role:'operador'})});
      box.remove();
      if(create.isConnected&&token===localStorage.getItem('phygital_token'))await users();
    }catch(e){status.textContent='❌ '+e.message}finally{button.disabled=false}
  };
}
const _users97=typeof users==='function'?users:null;
if(_users97){users=async function(){const out=await _users97();await injectMobileSupportAccount97();return out}}

async function showChatPhotos99(conversationId){
  const content=document.getElementById('content'),originalChat=document.getElementById('chatBox');if(!content||!originalChat||Number(LIVE_CHAT_ID)!==Number(conversationId))return;
  const old=document.getElementById('chatPhotos99');if(old)old.remove();
  const ticket=await ticketForConversationId(conversationId);if(!ticket)return;
  let rows=[];try{rows=await api(`/api/tickets/${ticket.id}/adjuntos`)}catch(_){return}
  const photos=(rows||[]).filter(x=>String(x.content_type||'').toLowerCase().startsWith('image/'));if(!photos.length)return;
  const box=document.createElement('div');box.id='chatPhotos99';box.className='case-photo-gallery';box.innerHTML=`<h3>📷 Fotos recibidas en este chat</h3><div class="muted">${photos.length} imagen(es) asociadas al ticket.</div><div class="case-photo-grid"></div>`;
  const grid=box.querySelector('.case-photo-grid');
  for(const p of photos){const item=document.createElement('div');item.className='case-photo-item';item.innerHTML=`<div class="case-photo-loading">Cargando...</div><div class="case-photo-meta">${esc(p.filename||'imagen')}</div>`;grid.appendChild(item);try{const url=await casePhotoBlobUrl(ticket.id,p.id);item.querySelector('.case-photo-loading')?.remove();const img=document.createElement('img');img.src=url;img.alt=p.filename||'Evidencia';img.onclick=()=>openCasePhoto(url);item.insertBefore(img,item.firstChild)}catch(_){item.querySelector('.case-photo-loading').textContent='No disponible'}}
  if(!originalChat.isConnected||document.getElementById('chatBox')!==originalChat||Number(LIVE_CHAT_ID)!==Number(conversationId))return;
  const target=content.querySelector('.case191-tools');if(target){if(!target.querySelector('.case-photo-gallery'))target.append(box)}else{const firstCard=content.querySelector('.card');if(firstCard)firstCard.insertAdjacentElement('afterend',box);else content.prepend(box)}
}
const _openChat99=typeof openChat==='function'?openChat:null;if(_openChat99){openChat=async function(id){const out=await _openChat99(id);setTimeout(()=>showChatPhotos99(id),80);return out}}

function diagnosticsIsAdmin(){try{return (typeof role==='function'?role():localStorage.getItem('phygital_role')||'')==='admin'}catch(_){return false}}
function diagEsc(v){return typeof esc==='function'?esc(String(v??'')):String(v??'').replace(/[&<>"]/g,s=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[s]))}
function diagJson(v){try{return JSON.stringify(v||{},null,2)}catch(_){return String(v||'')}}
function diagLocalTime(value,eventMs){
  try{
    const d=eventMs?new Date(Number(eventMs)):new Date(value);
    if(Number.isNaN(d.getTime()))return value||'';
    return new Intl.DateTimeFormat(undefined,{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:true,timeZoneName:'short'}).format(d);
  }catch(_){return value||''}
}
function diagEventClass(stage){const s=String(stage||'').toUpperCase();if(s.includes('ERROR')||s.includes('FAILED'))return 'error';if(s.includes('DISCARDED'))return 'discarded';return 'ok'}
function diagAppRow(r){
  const url=r.request_url||'Sin petición HTTP en este evento';
  return `<div class="diag-event ${diagEventClass(r.stage)}"><div class="diag-head"><span class="diag-stage">APP · ${diagEsc(r.stage||'EVENTO')}</span><span class="muted">${diagEsc(diagLocalTime(r.created_at,r.event_time_ms))}</span></div><div><b>Conversación:</b> ${diagEsc(r.conversation||'-')} · <b>App:</b> ${diagEsc(r.package_name||'-')}</div><div class="diag-text"><b>Texto:</b> ${diagEsc(r.text||'-')}</div><div class="diag-text"><b>Detalle:</b> ${diagEsc(r.detail||'-')}</div><div class="diag-url"><b>URL:</b> ${diagEsc(url)}</div><div class="muted">Dispositivo: ${diagEsc(r.device_id||'-')} · Android app: ${diagEsc(r.app_version||'-')} build ${diagEsc(r.build_code??'-')} · Responder: ${r.can_reply===true?'Sí':(r.can_reply===false?'No':'Sin comprobar')}</div><details><summary>Datos completos</summary><pre class="diag-raw">${diagEsc(diagJson(r))}</pre></details></div>`;
}
function diagMessageRow(r){
  const cls=r.direction==='inbound'?'ok':'';
  return `<div class="diag-event ${cls}"><div class="diag-head"><span class="diag-stage">BACKEND · ${diagEsc(String(r.direction||'').toUpperCase())}</span><span class="muted">${diagEsc(diagLocalTime(r.created_at))}</span></div><div><b>Chat:</b> ${diagEsc(r.wa_user_id||'-')} · conversación #${diagEsc(r.conversation_id||'-')} · estado ${diagEsc(r.conversation_state||'-')}</div><div><b>Ticket:</b> ${diagEsc(r.ticket_id||'-')} · ${diagEsc(r.ticket_status||'-')}</div><div class="diag-text"><b>${r.direction==='inbound'?'Escribió':'Respondió'}:</b> ${diagEsc(r.body||'')}</div><div class="diag-url"><b>URL:</b> ${diagEsc(r.request_url||'')}</div><details><summary>Payload completo</summary><pre class="diag-raw">${diagEsc(diagJson(r.raw_payload))}</pre></details></div>`;
}
function diagErrorRow(r){
 return `<div class="diag-event error"><div class="diag-head"><span class="diag-stage">BACKEND ERROR · ${diagEsc(r.action||'error')}</span><span class="muted">${diagEsc(diagLocalTime(r.created_at))}</span></div><div>${diagEsc(r.entity||'')} #${diagEsc(r.entity_id||'')}</div><pre class="diag-raw">${diagEsc(diagJson(r.details))}</pre></div>`;
}
function diagRouteRow(r){
  const blocked=(r.result==='blocked'||r.route_status==='blocked'||r.blocked_at);
  const cls=blocked?'error':'ok';
  return `<div class="diag-event ${cls}"><div class="diag-head"><span class="diag-stage">RUTA · ${diagEsc(r.stage||'evento')}</span><span class="muted">${diagEsc(diagLocalTime(r.created_at))}</span></div><div><b>Recibió:</b> ${diagEsc(r.text_received||'-')}</div><div><b>Estado:</b> ${diagEsc(r.state_before||'-')} → <b>Nodo:</b> ${diagEsc(r.node||'-')}</div><div><b>Regla:</b> ${diagEsc(r.rule||'-')}</div><div><b>Acción:</b> ${diagEsc(r.action||'-')}</div><div><b>Siguiente nodo:</b> ${diagEsc(r.next_node||'-')}</div><div><b>Resultado:</b> ${diagEsc(r.result||'-')}${r.blocked_at?' · <b>Bloqueado en:</b> '+diagEsc(r.blocked_at):''}</div><div class="muted">Conversación #${diagEsc(r.conversation_id||'-')} · Ticket #${diagEsc(r.ticket_id||'-')} · App ${diagEsc(r.package_name||'-')}</div><details><summary>Ruta completa / datos</summary><pre class="diag-raw">${diagEsc(diagJson(r))}</pre></details></div>`;
}
async function adminDiagnostics(){
 if(!diagnosticsIsAdmin())return err('Solo el administrador puede abrir el diagnóstico integral.');
 try{
   const data=await api('/api/admin/diagnostics?limit=500');
   const app=data.diagnostics||[],msgs=data.messages||[],errors=data.errors||[],routes=data.routes||[];
   const failures=app.filter(x=>/ERROR|FAILED/i.test(x.stage||'')).length;
   const discarded=app.filter(x=>/DISCARDED/i.test(x.stage||'')).length;
   const http500=app.filter(x=>/HTTP 500/i.test(x.detail||'')).length;
   $('content').innerHTML=`<div id="adminDiagnosticsRoot"><div class="section-title"><div><h2>🧪 Diagnóstico integral</h2><div class="muted">Solo administrador · seguimiento App Android ↔ Backend ↔ WhatsApp · horas mostradas en la zona local de este dispositivo</div></div><button id="diagRefresh" style="width:auto">Actualizar</button></div><div class="diag-admin-grid"><div class="card"><div class="diag-count">${app.length}</div><div class="diag-label">Eventos de la app</div></div><div class="card"><div class="diag-count">${failures}</div><div class="diag-label">Errores / fallos</div></div><div class="card"><div class="diag-count">${discarded}</div><div class="diag-label">Descartados</div></div><div class="card"><div class="diag-count">${http500}</div><div class="diag-label">HTTP 500</div></div></div><div class="diag-filter"><label>Buscar<input id="diagSearch" placeholder="texto, teléfono, URL, error..."></label><label>Vista<select id="diagView"><option value="app">Eventos de app</option><option value="messages">Mensajes backend</option><option value="routes">Ruta de decisiones</option><option value="errors">Errores backend</option><option value="all">Todo</option></select></label><button id="diagApply" style="width:auto">Filtrar</button></div><div class="card"><b>Backend base:</b><div class="diag-url">${diagEsc(data.base_url||'')}</div></div><div id="diagRows"></div></div>`;
   const render=()=>{const q=String($('diagSearch')?.value||'').toLowerCase(),view=$('diagView')?.value||'app';let html='';const match=x=>!q||diagJson(x).toLowerCase().includes(q);if(view==='app'||view==='all')html+=app.filter(match).map(diagAppRow).join('');if(view==='messages'||view==='all')html+=msgs.filter(match).map(diagMessageRow).join('');if(view==='routes'||view==='all')html+=routes.filter(match).map(diagRouteRow).join('');if(view==='errors'||view==='all')html+=errors.filter(match).map(diagErrorRow).join('');$('diagRows').innerHTML=html||'<div class="card muted">No hay registros para este filtro.</div>'};
   $('diagRefresh').onclick=adminDiagnostics;$('diagApply').onclick=render;$('diagSearch').onkeydown=e=>{if(e.key==='Enter')render()};$('diagView').onchange=render;render();
 }catch(x){err(x.message)}
}
document.addEventListener('DOMContentLoaded',()=>{const b=$('navDiagnostics');if(!b)return;b.classList.toggle('h',!diagnosticsIsAdmin());b.onclick=adminDiagnostics});
// The diagnostics screen is manual-refresh only. Automatic full rendering every
// 10 seconds reset filters, collapsed details and scroll position while the admin
// was investigating an error.
window.__phygitalDiagnosticsAutoRefreshDisabled=true;

async function installConversationBotToggle109(conversationId){
  if(!operate())return;
  const root=document.getElementById('content'),originalChat=document.getElementById('chatBox');if(!root||!originalChat||Number(LIVE_CHAT_ID)!==Number(conversationId))return;
  let rows=[];try{rows=await api('/api/conversaciones')}catch(_){return}
  if(!originalChat.isConnected||document.getElementById('chatBox')!==originalChat||Number(LIVE_CHAT_ID)!==Number(conversationId))return;
  const conv=(rows||[]).find(x=>Number(x.id)===Number(conversationId));if(!conv)return;
  const old=document.getElementById('conversationBotMode109');if(old)old.remove();
  const enabled=conv.bot_enabled!==false;
  const box=document.createElement('div');box.id='conversationBotMode109';box.className='card';
  box.style.margin='12px 0';
  box.innerHTML=`<div class="section-title"><div><b>🤖 Respuestas automáticas</b><div class="muted">${enabled?'El bot puede responder en esta conversación.':'Modo manual: el bot no responderá a este chat hasta que lo actives.'}</div></div><button id="toggleConversationBot109" style="width:auto">${enabled?'⏸️ Pausar bot':'▶️ Activar bot'}</button></div>`;
  const chatBox=document.getElementById('chatBox');
  const target=root.querySelector('.case191-tools');if(target)target.prepend(box);else if(chatBox)chatBox.insertAdjacentElement('beforebegin',box);else root.prepend(box);
  const btn=box.querySelector('#toggleConversationBot109');
  btn.onclick=async()=>{
    btn.disabled=true;
    try{
      await api('/api/conversaciones/'+conversationId+'/bot',{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:!enabled})});
      await openChat(conversationId);
    }catch(e){err(e.message);btn.disabled=false}
  };
}
const _openChat109=typeof openChat==='function'?openChat:null;
if(_openChat109){
  openChat=async function(id){
    const out=await _openChat109(id);
    setTimeout(()=>installConversationBotToggle109(id),40);
    return out;
  };
}

/* UI185: real, compact operations home. No sample metrics. */
let home185Busy=false,home185Boot=false,home185Rows=[],home185Timer=null,home189InboxAccess=false;
const home185Root=()=>document.getElementById('phygitalHome185');
function home185Nav(id){const b=document.getElementById(id);if(b&&!b.hidden&&!b.classList.contains('h')&&!b.classList.contains('ps-permission-hidden'))b.click()}
function home185Inbox(filter='Todas',recipient=''){if(!home189InboxAccess){home185Nav(filter==='Esperando asesor'||filter==='Todas'?'navHelp':'navConv');return}document.dispatchEvent(new CustomEvent('phygital:open-inbox',{detail:{filter,recipient}}))}
function home185FormatAge(at){if(!at)return 'Hora no disponible';const min=Math.max(0,Math.floor((Date.now()/1000-at)/60));return min<1?'Ahora':min<60?'Hace '+min+' min':min<1440?'Hace '+Math.floor(min/60)+' h':'Hace '+Math.floor(min/1440)+' d'}
function home185List(){
 const root=home185Root();if(!root)return;
 const q=String(document.getElementById('psSearch')?.value||'').trim().toLowerCase();
 const rows=home185Rows.filter(r=>[r.name,r.company,r.store,r.ticket,r.issue,r.recipient].join(' ').toLowerCase().includes(q));
 const host=root.querySelector('#home185Requests');host.replaceChildren();
 if(!rows.length){const empty=document.createElement('div');empty.className='home185-empty';empty.textContent=q?'No hay solicitudes que coincidan con tu búsqueda.':'No hay solicitudes de asesor pendientes.';host.append(empty);return}
 for(const r of rows){
  const item=document.createElement('article');item.className='home185-request';
  const avatar=document.createElement('span');avatar.className='home185-avatar';avatar.textContent=String(r.name||r.company||'SM').split(/\s+/).slice(0,2).map(x=>x[0]).join('').toUpperCase();
  const info=document.createElement('div');info.className='home185-request-info';
  const name=document.createElement('strong');name.textContent=r.company+' · '+r.store;
  const issue=document.createElement('div');issue.className='home185-issue';issue.textContent=r.issue;
  const meta=document.createElement('small');meta.textContent=home185FormatAge(r.at)+(r.ticket?' · '+r.ticket:'');
  info.append(name,issue,meta);
  const button=document.createElement('button');button.type='button';button.className='home185-primary';button.textContent='Atender';button.textContent=r.recipient?'Atender':'Ver solicitud';button.onclick=()=>r.recipient?home185Inbox('Todas',r.recipient):r.conversation_id?openChat(Number(r.conversation_id)):home185Nav('navHelp');
  item.append(avatar,info,button);host.append(item);
 }
}
function home185Service(id,on,yes,no){const node=document.getElementById(id);if(node){node.textContent='● '+(on?yes:no);node.className='home185-status '+(on?'on':'off')}}
async function refreshHome185(){
 const root=home185Root(),token=localStorage.getItem(TK);
 if(!root||!token||home185Busy)return;
 home185Busy=true;
 try{
  const d=await api('/api/whatsapp-web/pilot/workspace/overview');
  if(home185Root()!==root||localStorage.getItem(TK)!==token)return;
  home189InboxAccess=Boolean(d.workspace_access);
  for(const key of ['waiting','human','auto','tickets'])root.querySelector('[data-home-count="'+key+'"]').textContent=d[key]==null?'—':Number(d[key]);
  root.querySelector('#home185Pending').textContent=d.waiting==null?'Sin permiso':Number(d.waiting)+' pendientes';
  home185Service('home185WA',d.connected,'Conectado','Desconectado');
  home185Service('home185Bot',d.bot_enabled,'Activo','Desactivado');
  home185Service('home185TopStatus',d.connected,'WhatsApp conectado','WhatsApp desconectado');
  const badge=document.getElementById('home185BellCount');if(badge)badge.textContent=Number(d.waiting||0);
  const navBadge=document.getElementById('home185NavBadge');if(navBadge)navBadge.textContent=Number(d.waiting||0);
  home185Rows=Array.isArray(d.pending)?d.pending:[];
  home185List();
  const dist=root.querySelector('#home185Distribution');dist.replaceChildren();
  const items=Array.isArray(d.distribution)?d.distribution:[];
  const max=Math.max(1,items.reduce((total,x)=>total+Number(x.count||0),0));
  if(!items.length){const msg=document.createElement('p');msg.className='home185-muted';msg.textContent='No hay tickets abiertos.';dist.append(msg)}
  for(const row of items){const line=document.createElement('div');line.className='home185-dist';const label=document.createElement('div');const title=document.createElement('span');title.textContent=row.company;const count=document.createElement('b');count.textContent=Number(row.count||0);label.append(title,count);const track=document.createElement('div');track.className='home185-track';const fill=document.createElement('i');fill.style.width=Math.min(100,Math.max(0,Number(row.count||0)*100/max))+'%';track.append(fill);line.append(label,track);dist.append(line)}
  root.querySelector('#home185Error').textContent=d.summary_source==='core'?'Resumen de empresas autorizadas · Sin acceso a la bandeja compartida. Chatbot activo: conversaciones abiertas del sistema.':'';
 }catch(e){
  if(home185Root()!==root||localStorage.getItem(TK)!==token)return;
  home189InboxAccess=false;home185Rows=[];for(const n of root.querySelectorAll('[data-home-count]'))n.textContent='—';
  root.querySelector('#home185Pending').textContent='Sin datos';
  root.querySelector('#home185Requests').textContent='No fue posible consultar el resumen. Puedes acceder a las secciones autorizadas desde el menú.';
  root.querySelector('#home185Distribution').replaceChildren();
  for(const id of ['home185WA','home185Bot','home185TopStatus']){const n=document.getElementById(id);if(n){n.textContent='● Sin verificar';n.className='home185-status off'}}
  for(const id of ['home185BellCount','home185NavBadge']){const n=document.getElementById(id);if(n)n.textContent='—'}
  root.querySelector('#home185Error').textContent='No fue posible consultar el resumen de la bandeja.';
 }finally{home185Busy=false}
}
function installHome185Chrome(){
 const nav=document.querySelector('.ps-side .nav'),general=document.getElementById('navGeneral');
 if(general&&general.dataset.home185!=='1'){general.dataset.home185='1';general.innerHTML='<span>⚑</span><span>Inicio</span>';general.onclick=()=>renderGeneralDashboard()}
 const help=document.getElementById('navHelp');if(help&&help.textContent.includes('Inicio / Solicitudes'))help.innerHTML='<span>⚑</span><span>Solicitudes</span>';
 if(nav&&!nav.querySelector('#home185AdminLabel')){const label=document.createElement('div');label.id='home185AdminLabel';label.className='home185-nav-label';label.textContent='ADMINISTRACIÓN';nav.append(label)}
 const inbox=document.getElementById('navWhatsAppPilot');
 if(inbox&&!document.getElementById('home185NavBadge')){const badge=document.createElement('span');badge.id='home185NavBadge';badge.textContent='—';inbox.append(badge)}
 const top=document.querySelector('.ps-topbar');
 if(top&&!document.getElementById('home185TopStatus')){
  const status=document.createElement('span');status.id='home185TopStatus';status.className='home185-status off';status.textContent='● Consultando conexión';
  const bell=document.createElement('button');bell.type='button';bell.id='home185Bell';bell.innerHTML='🔔 <b id="home185BellCount">—</b>';bell.title='Solicitudes pendientes';bell.onclick=()=>home185Inbox('Esperando asesor');
  const profile=top.querySelector('.ps-profile');top.insertBefore(status,profile);top.insertBefore(bell,profile);
 }
 const search=document.getElementById('psSearch');
 if(search&&!search.dataset.home185){search.dataset.home185='1';search.addEventListener('input',home185List)}
 if(search)search.placeholder=home185Root()?'🔎 Buscar solicitud, tienda o contacto...':'🔎 Buscar en la vista actual...';
}
renderGeneralDashboard=async function(){
 if(typeof LIVE_VIEW!=='undefined')LIVE_VIEW='general';if(typeof LIVE_CHAT_ID!=='undefined')LIVE_CHAT_ID=null;
 try{sessionStorage.setItem('phygital_dashboard_view_v1','general')}catch(_){}
 const content=document.getElementById('content');if(!content)return;
 err('');
 content.innerHTML='<section id="phygitalHome185" aria-label="Centro de atención"><div class="home185-kpis"><button class="home185-kpi" data-home-filter="Esperando asesor"><span class="home185-icon">💬</span><strong data-home-count="waiting">—</strong><b>Esperando asesor</b><small>Ver detalles →</small></button><button class="home185-kpi" data-home-filter="En atención humana"><span class="home185-icon">👥</span><strong data-home-count="human">—</strong><b>Atención humana</b><small>Ver detalles →</small></button><button class="home185-kpi" data-home-filter="Chatbot activo"><span class="home185-icon">🤖</span><strong data-home-count="auto">—</strong><b>Chatbot activo</b><small>Ver detalles →</small></button><button class="home185-kpi" id="home185Tickets"><span class="home185-icon">🎫</span><strong data-home-count="tickets">—</strong><b>Tickets abiertos</b><small>Ver detalles →</small></button></div><div class="home185-columns"><section class="home185-panel"><div class="home185-panel-head"><h2>Solicitudes que requieren atención</h2><span class="home185-pending" id="home185Pending">Consultando</span></div><div id="home185Requests" aria-live="polite" class="home185-requests">Consultando solicitudes...</div><div class="home185-panel-footer"><button type="button" id="home185All">Ver bandeja de atención →</button></div></section><section class="home185-panel"><h2>Estado del servicio</h2><div class="home185-service"><span id="home185WA" class="home185-status off">● Consultando</span><b>WhatsApp</b></div><div class="home185-service"><span id="home185Bot" class="home185-status off">● Consultando</span><b>Chatbot</b></div><h3>Distribución de casos abiertos</h3><div id="home185Distribution"></div><div class="home185-callout">ⓘ La atención humana mantiene el chatbot bloqueado hasta que el asesor lo reactive o finalice.</div></section></div><div class="home185-footer"><span id="home185Error" role="status"></span><span>UI 2026.12.10-191</span></div></section>';
 const root=home185Root();
 root.querySelectorAll('[data-home-filter]').forEach(b=>b.onclick=()=>home185Inbox(b.dataset.homeFilter));
 root.querySelector('#home185Tickets').onclick=()=>home185Nav('navTickets');
 root.querySelector('#home185All').onclick=()=>home185Inbox();
 home185Rows=[];installHome185Chrome();markDashboardNavActive('navGeneral');
 const search=document.getElementById('psSearch');if(search)search.value='';
 window.scrollTo({top:0});await refreshHome185();
};
const _home185Decorate=typeof decorateDashboardView==='function'?decorateDashboardView:null;
if(_home185Decorate){decorateDashboardView=function(){if(!home185Root())_home185Decorate();document.getElementById('dashOverview')?.remove();installHome185Chrome()}}
const _home185Help=help;
help=async function(...args){if(home185Boot)return renderGeneralDashboard();return _home185Help(...args)};
const _home185Show=show;
show=async function(...args){home185Boot=true;try{const out=await _home185Show(...args);if(!home185Root()&&(!LIVE_VIEW||LIVE_VIEW==='help'||LIVE_VIEW==='general'))await renderGeneralDashboard();installHome185Chrome();return out}finally{home185Boot=false}};
document.addEventListener('DOMContentLoaded',()=>{
 const content=document.getElementById('content'),nav=document.querySelector('#app');
 if(content)new MutationObserver(()=>installHome185Chrome()).observe(content,{childList:true});
 if(nav)new MutationObserver(()=>installHome185Chrome()).observe(nav,{childList:true,subtree:true});
 home185Timer=setInterval(()=>{if(home185Root())refreshHome185()},10000);
});


/* UI189: permission matrix, exclusively primary administrator. */
function installPermissions189(){
 const nav=document.querySelector('.ps-side .nav');let b=document.getElementById('navPermissions189');
 if(!psIsSuperAdmin()){b?.remove();return}
 if(!nav||b)return;
 b=document.createElement('button');b.id='navPermissions189';b.type='button';b.innerHTML='<span>🔐</span><span>Permisos</span>';b.onclick=renderPermissions189;nav.append(b);
}
function permissionMark189(value){return value===null?'<span class="perm189-config">Configurable</span>':value?'<span class="perm189-yes" title="Permitido">✓</span>':'<span class="perm189-no" title="No permitido">✕</span>'}
async function renderPermissions189(){
 if(!psIsSuperAdmin())return;
 LIVE_VIEW='permissions';LIVE_CHAT_ID=null;markDashboardNavActive('navPermissions189');
 const host=$('content'),token=localStorage.getItem(TK);if(!host)return;
 host.innerHTML='<section id="permissions189"><h2>🔐 Permisos</h2><p class="muted">Consultando permisos reales...</p></section>';
 const root=$('permissions189');
 try{
  const [catalog,users,wa]=await Promise.all([api('/api/access-control/catalog'),api('/api/access-control/users'),api('/api/whatsapp-web/pilot/workspace/users')]);
  if($('permissions189')!==root||token!==localStorage.getItem(TK)||!psIsSuperAdmin())return;
  const roles=['admin','gerente','operador','lector'],labels=['Super Admin','Gerente','Operador','Lector'];
  const header='<thead><tr><th>Función</th>'+labels.map(r=>'<th>'+r+'</th>').join('')+'</tr></thead>';
  const rows=[
    ['Indicadores generales',[true,true,true,true]],['Estado del servicio',[true,true,true,true]],
    ['Tickets de empresas autorizadas',[true,true,true,true]],['Solicitudes autorizadas',[true,true,true,true]],
    ['Leer WhatsApp',[true,null,null,null]],['Enviar WhatsApp',[true,null,null,false]],['Vincular WhatsApp',[true,false,false,false]]
  ];
  const matrix='<table class="perm189-table">'+header+'<tbody>'+rows.map(([label,values])=>'<tr><td>'+esc(label)+'</td>'+values.map(v=>'<td>'+permissionMark189(v)+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
  const catalogRows=catalog.permissions.map(p=>'<tr><td>'+esc(p.label)+'</td>'+roles.map(role=>'<td>'+permissionMark189(role==='admin'||Boolean(catalog.role_templates[role]?.[p.key]))+'</td>').join('')+'</tr>').join('');
  root.innerHTML='<h2>🔐 Permisos</h2><p class="muted">Control central de accesos · Solo Super Admin</p><div class="perm189-card"><h3>Permisos por rol</h3><p class="muted">Reglas generales. Los datos operativos respetan las empresas y permisos de cada usuario.</p><div class="perm189-scroll">'+matrix+'</div><details><summary>Ver permisos predeterminados de todas las funciones</summary><div class="perm189-scroll"><table class="perm189-table">'+header+'<tbody>'+catalogRows+'</tbody></table></div><p class="muted">Los permisos individuales pueden diferir de la plantilla.</p></details></div><div class="perm189-card"><h3>WhatsApp · Configuración individual</h3><p class="muted">Marca o desmarca lectura y envío. Vinculación reservada al Super Admin. La bandeja compartida requiere acceso a todas las empresas.</p><div class="perm189-scroll"><table class="perm189-table"><thead><tr><th>Usuario</th><th>Rol</th><th>Leer</th><th>Enviar</th><th>Vincular</th><th>Estado efectivo</th><th>Guardar</th></tr></thead><tbody id="perm189WhatsApp"></tbody></table></div></div><div class="perm189-card"><h3>Permisos individuales del dashboard</h3><p class="muted">Selecciona un usuario y ajusta las funciones. No cambia su rol ni empresas asignadas.</p><select id="perm189User"></select><div id="perm189Details" class="perm189-scroll"></div><button id="perm189Save" type="button">Guardar permisos del usuario</button><p id="perm189Result" role="status"></p></div>';
  const tb=root.querySelector('#perm189WhatsApp');
  const adminRow=document.createElement('tr');adminRow.innerHTML='<td>admin</td><td>Super Admin</td><td>'+permissionMark189(true)+'</td><td>'+permissionMark189(true)+'</td><td>'+permissionMark189(true)+'</td><td>Completo</td><td>Protegido</td>';tb.append(adminRow);
  for(const u of wa.users){
   const tr=document.createElement('tr'),name=document.createElement('td'),role=document.createElement('td');name.textContent=u.username;role.textContent=u.role;
   const cell=()=>document.createElement('td'),readCell=cell(),sendCell=cell(),linkCell=cell(),state=cell(),action=cell();
   const read=document.createElement('input'),send=document.createElement('input');read.type=send.type='checkbox';
   read.setAttribute('aria-label','Leer WhatsApp: '+u.username);send.setAttribute('aria-label','Enviar WhatsApp: '+u.username);
   read.checked=u.configured_mode==='read'||u.configured_mode==='send';send.checked=u.configured_mode==='send'&&u.role!=='lector';
   read.disabled=!u.active||!u.scope_ok;send.disabled=read.disabled||u.role==='lector';
   read.onchange=()=>{if(!read.checked)send.checked=false};send.onchange=()=>{if(send.checked)read.checked=true};
   readCell.append(read);sendCell.append(send);linkCell.innerHTML=permissionMark189(false);
   state.textContent=!u.active?'Inactivo':!u.scope_ok?'Empresas limitadas':({off:'Desactivado',read:'Solo lectura',send:'Lectura y envío'}[u.mode]||'Desactivado');
   const save=document.createElement('button');save.type='button';save.textContent=read.disabled?'Retirar permiso':'Guardar';save.disabled=read.disabled&&u.configured_mode==='off';
   save.onclick=async()=>{save.disabled=true;try{const mode=read.disabled?'off':send.checked?'send':read.checked?'read':'off';await api('/api/whatsapp-web/pilot/workspace/users/'+u.id,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode})});if($('permissions189')!==root)return;state.textContent=({off:'Desactivado',read:'Solo lectura',send:'Lectura y envío'}[mode]);state.textContent+=' · Guardado';if(read.disabled){read.checked=send.checked=false}else save.disabled=false}catch(e){state.textContent=e.message;save.disabled=false}};
   action.append(save);tr.append(name,role,readCell,sendCell,linkCell,state,action);tb.append(tr);
  }
  const select=root.querySelector('#perm189User'),details=root.querySelector('#perm189Details'),save=root.querySelector('#perm189Save'),result=root.querySelector('#perm189Result');
  for(const u of users){const o=document.createElement('option');o.value=String(u.id);o.textContent=u.username+' · '+u.role;select.append(o)}
  function draw(){const u=users.find(x=>String(x.id)===select.value);details.replaceChildren();result.textContent='';save.disabled=!u;if(!u)return;
   const table=document.createElement('table');table.className='perm189-table';table.innerHTML='<thead><tr><th>Función</th><th>Plantilla del rol</th><th>Permiso actual</th></tr></thead>';const body=document.createElement('tbody');
   for(const p of catalog.permissions){const tr=document.createElement('tr'),label=document.createElement('td'),preset=document.createElement('td'),actual=document.createElement('td'),cb=document.createElement('input');label.textContent=p.label;preset.innerHTML=permissionMark189(Boolean(catalog.role_templates[u.role]?.[p.key]));cb.type='checkbox';cb.dataset.permission=p.key;cb.checked=Boolean(u.permissions[p.key]);cb.setAttribute('aria-label',p.label);actual.append(cb);tr.append(label,preset,actual);body.append(tr)}table.append(body);details.append(table)
  }
  select.onchange=draw;draw();
  save.onclick=async()=>{const u=users.find(x=>String(x.id)===select.value);if(!u)return;const changes={};details.querySelectorAll('input[data-permission]').forEach(cb=>{const key=cb.dataset.permission;if(cb.checked!==Boolean(u.permissions[key]))changes[key]=cb.checked});if(!Object.keys(changes).length){result.textContent='No hay cambios pendientes.';return}save.disabled=select.disabled=true;try{const d=await api('/api/access-control/users/'+u.id+'/permissions',{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({permissions:changes})});u.permissions=d.permissions;result.textContent='Permisos guardados correctamente.'}catch(e){result.textContent=e.message}finally{save.disabled=select.disabled=false}};
 }catch(e){if($('permissions189')===root)root.textContent='No se pudieron consultar los permisos: '+e.message}
}
const _perm189Chrome=installHome185Chrome;installHome185Chrome=function(){_perm189Chrome();installPermissions189()};

const _wa190LiveRefresh=typeof liveRefresh==='function'?liveRefresh:null;if(_wa190LiveRefresh){liveRefresh=async function(){if(document.getElementById('phygitalWhatsAppWorkspace'))return;return _wa190LiveRefresh()}};


/* UI191: case chats use the same three-panel visual language, but keep
   their original conversation id, endpoints, permission checks and actions. */
let case191Opening=0,case191Drafts=new Map(),case191Token='',case191RefreshBusy=false,case191Sending=null;
function case191Node(tag,cls,text){const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=text;return node}
function case191Current(id,box){return Number(LIVE_CHAT_ID)===Number(id)&&LIVE_VIEW==='chat'&&box&&box.isConnected&&$('chatBox')===box}
function case191Name(row){return row?.customer_name||row?.contact_name||row?.company_name||'Conversación'}
function case191Number(row){const v=String(row?.wa_user_id||'');const m=v.match(/(?:^|:)(52[0-9]{10})$/);return m?'+'+m[1]:''}
function case191Remember(){const token=localStorage.getItem(TK)||'';if(token!==case191Token){case191Token=token;case191Drafts.clear();return}const root=$('case191Workspace'),input=$('replyText');if(root&&input&&case191Sending!==root.dataset.conversation)case191Drafts.set(root.dataset.conversation,input.value)}
function case191Filter(root,rows,id,query=''){
 const list=root.querySelector('.case191-list');if(!list)return;
 const needle=query.trim().toLowerCase(),oldTop=list.scrollTop;
 list.replaceChildren();
 for(const row of rows){const name=case191Name(row),number=case191Number(row);if(![name,number,row.company_name,row.state,row.status,row.id].join(' ').toLowerCase().includes(needle))continue;
  const b=case191Node('button','case191-contact'+(Number(row.id)===Number(id)?' active':''));b.type='button';b.setAttribute('aria-pressed',String(Number(row.id)===Number(id)));
  const avatar=case191Node('span','case191-avatar',name.split(/\s+/).slice(0,2).map(x=>x[0]).join('').toUpperCase());
  const detail=case191Node('span','case191-contact-text');detail.append(case191Node('strong','',name),case191Node('small','',number||'Caso #'+row.id),case191Node('small','case191-status',({closed:'Finalizada',human_active:'Atención humana',help_pending:'Esperando asesor',bot_paused:'Chatbot pausado',open:'Abierta'})[row.status]||row.status||'Sin estado'));
  b.append(avatar,detail);b.onclick=()=>{if(Number(row.id)!==Number(id)){case191Remember();openChat(Number(row.id))}};list.append(b);
 }
 if(!list.children.length)list.append(case191Node('p','case191-muted','No hay conversaciones coincidentes.'));
 list.scrollTop=oldTop;
}
function case191Arrange(root,id,box,record,rows){
 if(!case191Current(id,box))return;
 const host=$('content'),old=[...host.children],back=$('backChats'),input=$('replyText'),send=$('sendReply');
 const layout=case191Node('div','case191-layout');root.append(layout);
 const left=case191Node('aside','case191-left'),center=case191Node('section','case191-center'),right=case191Node('aside','case191-right');
 const top=case191Node('div','case191-top');top.append(case191Node('h2','','💬 Conversación de soporte'),case191Node('span','case191-muted','Expediente #'+id+' · Historial autorizado'));
 const leftHead=case191Node('div','case191-left-head'),search=case191Node('input');search.placeholder='Buscar conversación, tienda o ticket…';search.setAttribute('aria-label','Buscar conversaciones autorizadas');leftHead.append(case191Node('h3','','Conversaciones'),search);
 const list=case191Node('div','case191-list');left.append(leftHead,list);
 const chatHead=case191Node('div','case191-chat-head'),identity=case191Node('div','case191-identity'),name=case191Name(record),avatar=case191Node('span','case191-avatar',name.split(/\s+/).slice(0,2).map(x=>x[0]).join('').toUpperCase());
 identity.append(case191Node('strong','',name),case191Node('small','',case191Number(record)||'Conversación #'+id));
 const details=case191Node('button','case191-icon','ⓘ');details.type='button';details.title='Mostrar datos y controles del expediente';details.setAttribute('aria-label',details.title);details.setAttribute('aria-expanded','true');details.onclick=()=>{const closed=layout.classList.toggle('case191-hide-right');details.setAttribute('aria-expanded',String(!closed))};
 if(back){back.textContent='←';back.title='Volver a conversaciones';back.setAttribute('aria-label','Volver a conversaciones');chatHead.append(back)}
 chatHead.append(avatar,identity,details);
 const status=case191Node('div','case191-chat-status');status.append(case191Node('span','','● '+(({closed:'Finalizada',human_active:'Atención humana',help_pending:'Esperando asesor',bot_paused:'Chatbot pausado',open:'Conversación abierta'})[record?.status]||'Historial del expediente')));
 const composer=case191Node('div','case191-composer');
 if(input&&send){input.placeholder='Escribe un mensaje…';send.textContent='➤ Enviar';composer.append(input,send);input.value=case191Drafts.get(String(id))||input.value;input.addEventListener('input',()=>case191Drafts.set(String(id),input.value));const original=send.onclick;send.onclick=async function(event){if(case191Sending||!input.value.trim()||typeof original!=='function')return;case191Sending=String(id);case191Drafts.delete(String(id));send.disabled=true;try{await original.call(send,event)}finally{case191Sending=null;if(input.isConnected){case191Drafts.set(String(id),input.value);send.disabled=false}}}}else composer.append(case191Node('span','case191-muted','Consulta de historial · Solo lectura'));
 center.append(chatHead,status,box,composer);
 const rightHead=case191Node('div','case191-right-head'),close=case191Node('button','case191-icon','×');close.type='button';close.title='Cerrar datos';close.onclick=()=>details.click();rightHead.append(case191Node('h3','','Ticket y cliente'),close);
 const client=case191Node('div','case191-client');for(const [label,value] of [['Empresa',record?.company_name||'Sin identificar'],['Contacto',case191Number(record)||'Por identificar'],['Conversación','#'+id]]){const field=case191Node('div','case191-field');field.append(case191Node('small','',label),case191Node('strong','',value));client.append(field)}
 const tools=case191Node('div','case191-tools');right.append(rightHead,client,tools);
 // Move existing live nodes, not copies. Preserve ticket tracking, case actions,
 // reply handlers, bot toggle and photographic evidence with their original rights.
 const excluded=new Set([back,input,send,box]);
 for(const node of old){if(excluded.has(node)||node===root)continue;if(node.tagName==='H2'&&node.textContent.trim()==='Chat')continue;
  if(node.tagName==='DIV'&&!node.querySelector('button,input,select,textarea,.card')&&node.children.length===1&&node.firstElementChild?.tagName==='B'&&!node.className)continue;
  tools.append(node);
 }
 layout.append(left,center,right);root.prepend(top);host.replaceChildren(root);
 if(matchMedia('(max-width:1000px)').matches){layout.classList.add('case191-hide-right');details.setAttribute('aria-expanded','false')}
 search.oninput=()=>case191Filter(root,rows,id,search.value);case191Filter(root,rows,id);
 box.scrollTop=box.scrollHeight;
}
const _case191OpenChat=openChat;
openChat=async function(id){
 id=Number(id);if(!Number.isInteger(id)||id<=0)return;
 case191Remember();const generation=++case191Opening,token=localStorage.getItem(TK);
 await _case191OpenChat(id);
 const box=$('chatBox');if(generation!==case191Opening||!case191Current(id,box)||localStorage.getItem(TK)!==token)return;
 let rows=[];try{rows=await api('/api/conversaciones')}catch(_){}
 if(generation!==case191Opening||!case191Current(id,box)||localStorage.getItem(TK)!==token)return;
 const record=rows.find(x=>Number(x.id)===id)||{id};const root=case191Node('section','case191-workspace');root.id='case191Workspace';root.dataset.conversation=String(id);
 case191Arrange(root,id,box,record,rows);
};
const _case191LiveChat=liveChat;
liveChat=async function(){
 const root=$('case191Workspace');if(!root)return _case191LiveChat();
 const box=$('chatBox'),id=Number(root.dataset.conversation),token=localStorage.getItem(TK);if(case191RefreshBusy||!case191Current(id,box))return;
 case191RefreshBusy=true;
 try{
  const msgs=await api('/api/conversaciones/'+id+'/mensajes');
  if(!case191Current(id,box)||localStorage.getItem(TK)!==token||$('case191Workspace')!==root)return;
  const signature=JSON.stringify(msgs);if(root.dataset.messageSignature===signature)return;root.dataset.messageSignature=signature;
  const nearBottom=box.scrollHeight-box.scrollTop-box.clientHeight<80,top=box.scrollTop;
  const old=new Map([...box.children].filter(x=>x.dataset.messageKey).map(x=>[x.dataset.messageKey,x]));
  const nodes=msgs.map((m,i)=>{const key=JSON.stringify([m.id??i,m.direction,m.body,m.created_at,m.sender,m.delivery?.delivery_status]);if(old.has(key))return old.get(key);const bubble=case191Node('div','bubble '+(m.direction==='inbound'?'in':'out'));bubble.dataset.messageKey=key;bubble.append(case191Node('b','',m.direction==='inbound'?'Cliente':m.sender||'Bot'),case191Node('div','',m.body||''),case191Node('div','muted',m.created_at||''));if(m.direction==='outbound'&&m.delivery?.delivery_status)bubble.append(case191Node('div','delivery-state','Estado: '+m.delivery.delivery_status));return bubble});
  if(!nodes.length)nodes.push(case191Node('div','muted','Sin mensajes.'));
  const keep=new Set(nodes);for(const node of [...box.children])if(!keep.has(node))node.remove();nodes.forEach((node,i)=>{if(box.children[i]!==node)box.insertBefore(node,box.children[i]||null)});
  box.scrollTop=nearBottom?box.scrollHeight:top;
 }catch(_){}finally{case191RefreshBusy=false}
};


/* UI192: company history, using existing scoped APIs and preserving original row actions. */
let history192Company=null,history192Generation=0;
const history192Original=conv;
conv=async function(companyId=null){
 if(!psHas('view_conversations'))return err('No tienes permiso para consultar conversaciones.');
 const generation=++history192Generation,token=localStorage.getItem(TK),host=$('content');
 if(companyId!==null){
 history192Company=Number(companyId);await history192Original(companyId);
 if(generation!==history192Generation||LIVE_VIEW!=='conv'||token!==localStorage.getItem(TK))return;
 const back=case191Node('button','','← Todas las empresas');back.type='button';back.style.width='auto';back.onclick=()=>conv();host.prepend(back);
 try{
 const [rows,companies]=await Promise.all([api('/api/conversaciones?company_id='+encodeURIComponent(companyId)),api('/api/empresas/listar')]);
 if(generation!==history192Generation||LIVE_VIEW!=='conv'||token!==localStorage.getItem(TK))return;
 const company=companies.find(c=>Number(c.id)===Number(companyId));if(!company)throw Error('Empresa no disponible');
 const scoped=rows.filter(r=>Number(r.company_id)===Number(companyId));
 let tickets=[];try{tickets=await api('/api/tickets?company_id='+encodeURIComponent(companyId))}catch(_){}
 if(generation!==history192Generation||LIVE_VIEW!=='conv'||token!==localStorage.getItem(TK))return;
 const root=case191Node('section','history192');root.id='history192Detail';
 root.append(case191Node('h2','',company.nombre+' · Historial'),case191Node('p','muted',scoped.length+' conversaciones recientes, incluidas las finalizadas.'));
 const search=case191Node('input');search.placeholder='Buscar contacto, tienda, teléfono o ticket…';root.append(search);
 const list=case191Node('div','history192-list');root.append(list);
 const previous=new Map([...host.querySelectorAll('.row[data-conv]')].map(n=>[Number(n.dataset.conv),n]));
 const ticketById=new Map((Array.isArray(tickets)?tickets:[]).filter(t=>scoped.some(r=>Number(r.id)===Number(t.conversation_id))).map(t=>[Number(t.conversation_id),t]));
 for(const row of scoped){
 const t=ticketById.get(Number(row.id))||{},node=case191Node('div','history192-record');
 const identity=case191Node('div','');identity.append(case191Node('strong','',row.customer_name||row.contact_name||case191Number(row)||row.wa_user_id||'Conversación #'+row.id),case191Node('small','muted',[t.store_name,t.code,row.status==='closed'?'Finalizada':row.status].filter(Boolean).join(' · ')));
 const open=case191Node('button','','Abrir chat →');open.type='button';open.onclick=()=>openChat(Number(row.id));
 node.append(identity,open);
 const original=previous.get(Number(row.id));if(original){const controls=original.querySelector('.toolbar');if(controls){controls.querySelector('.open-human-chat')?.remove();node.append(controls)}}
 node.dataset.conv=String(row.id);node.dataset.search=[company.nombre,row.wa_user_id,row.customer_name,row.contact_name,row.status,t.store_name,t.code,row.id].join(' ').toLowerCase();
 list.append(node);
 }
 if(!scoped.length)list.append(case191Node('p','muted','No hay conversaciones registradas para esta empresa.'));
 search.oninput=()=>{const q=search.value.trim().toLowerCase();for(const row of list.querySelectorAll('.history192-record'))row.hidden=!row.dataset.search.includes(q)};
 host.replaceChildren(back,root);if(typeof psPermissionSweep==='function')psPermissionSweep();
 }catch(e){if(generation===history192Generation&&LIVE_VIEW==='conv'&&token===localStorage.getItem(TK))host.append(case191Node('p','muted',e.message))}
 return;
 }
 history192Company=null;LIVE_VIEW='conv';LIVE_CHAT_ID=null;
 host.replaceChildren(case191Node('h2','','Historial por empresa'),case191Node('p','muted','Cargando empresas autorizadas…'));
 try{
 const [companies,rows]=await Promise.all([api('/api/empresas/listar'),api('/api/conversaciones')]);
 if(generation!==history192Generation||LIVE_VIEW!=='conv'||token!==localStorage.getItem(TK))return;
 const root=case191Node('section','history192');root.id='history192';
 root.append(case191Node('h2','','Historial de conversaciones'),case191Node('p','muted','Selecciona una empresa para consultar sus conversaciones y expedientes.'));
 const search=case191Node('input');search.placeholder='Buscar empresa…';search.setAttribute('aria-label','Buscar empresa');root.append(search);
 const grid=case191Node('div','history192-grid');root.append(grid);
 const allowed=USER_ACCESS?.company_ids;
 const visible=(Array.isArray(companies)?companies:[]).filter(c=>c.activa!==false&&(psIsSuperAdmin()||allowed===null||Array.isArray(allowed)&&allowed.map(Number).includes(Number(c.id))));
 function draw(){grid.replaceChildren();for(const c of visible){if(!String(c.nombre).toLowerCase().includes(search.value.trim().toLowerCase()))continue;
 const related=rows.filter(r=>Number(r.company_id)===Number(c.id)),closed=related.filter(r=>r.status==='closed').length;
 const b=case191Node('button','history192-card');b.type='button';const initials=String(c.nombre||'Empresa').split(/\s+/).slice(0,2).map(x=>x[0]).join('').toUpperCase();
 b.append(case191Node('span','history192-avatar',initials),case191Node('strong','',c.nombre),case191Node('small','','Conversaciones recientes'),case191Node('span','history192-count',String(related.length)),case191Node('small','',closed+' finalizadas · '+(related.length-closed)+' restantes'),case191Node('span','history192-open','Ver historial →'));b.onclick=()=>conv(Number(c.id));grid.append(b)}
 if(!grid.children.length)grid.append(case191Node('p','muted','No hay empresas disponibles.'))}
 search.oninput=draw;draw();host.replaceChildren(root);
 }catch(e){if(generation===history192Generation&&LIVE_VIEW==='conv'&&token===localStorage.getItem(TK))host.replaceChildren(case191Node('p','muted',e.message))}
};
// Bind the actual history menu directly, after all legacy navigation listeners.
function history192Bind(){const b=$('navConv');if(!b)return;b.onclick=()=>{if(typeof markDashboardNavActive==='function')markDashboardNavActive('navConv');if(typeof rememberDashboardView==='function')rememberDashboardView('conv');conv()};}
document.addEventListener('DOMContentLoaded',history192Bind);
history192Bind();
const history192Arrange=case191Arrange;
case191Arrange=function(root,id,box,record,rows){
 const scope=record?.company_id;
 history192Arrange(root,id,box,record,rows.filter(x=>x.company_id===scope));
 const back=$('backChats');if(back&&history192Company!==null&&Number(history192Company)===Number(scope))back.onclick=()=>conv(history192Company);
};
const case192Urls=new Map();
let case192MediaBusy=false,case192MediaScope='';
function case192ClearMedia(){for(const url of case192Urls.values())URL.revokeObjectURL(url);case192Urls.clear()}
async function case192Media(){
 const root=$('case191Workspace'),box=$('chatBox'),token=localStorage.getItem(TK)||'',id=Number(root?.dataset.conversation);
 if(!root||!case191Current(id,box)){case192ClearMedia();case192MediaScope='';return}
 const scope=token+':'+id;if(scope!==case192MediaScope){case192ClearMedia();case192MediaScope=scope}
 if(case192MediaBusy)return;case192MediaBusy=true;
 try{
 const current=()=>case191Current(id,box)&&$('case191Workspace')===root&&token===localStorage.getItem(TK);
 const ticket=await ticketForConversationId(id);if(!current())return;
 const rows=ticket?await api('/api/tickets/'+ticket.id+'/adjuntos'):[];if(!current())return;
 const photos=rows.filter(p=>/^image\/(jpeg|png|webp|gif|bmp|avif)$/i.test(p.content_type||'')&&p.message_id!=null);
 for(const bubble of box.querySelectorAll('[data-message-key]')){
 let key;try{key=JSON.parse(bubble.dataset.messageKey)}catch(_){continue}
 const linked=photos.filter(p=>Number(p.message_id)===Number(key[0]));
 const hint=/imagen recibida|foto recibida|envi[oó] una (?:foto|imagen)/i.test(String(key[2]||''));
 if(!linked.length&&!hint)continue;
 let area=bubble.querySelector('.case192-media');if(!area){area=case191Node('div','case192-media');bubble.insertBefore(area,bubble.querySelector('.muted'))}
 if(!linked.length){area.textContent='Imagen no disponible';continue}
 if(area.dataset.ids!==linked.map(p=>p.id).join(',')){area.replaceChildren();area.dataset.ids=linked.map(p=>p.id).join(',')}
 for(const p of linked){if(area.querySelector('[data-photo="'+Number(p.id)+'"]'))continue;
 const item=case191Node('div','case192-photo');item.dataset.photo=String(Number(p.id));item.textContent='Cargando imagen…';area.append(item);
 try{const cacheKey=ticket.id+':'+p.id;let url=case192Urls.get(cacheKey);
 if(!url){const response=await fetch('/api/tickets/'+ticket.id+'/adjuntos/'+p.id,{headers:headers(),cache:'no-store'});if(!response.ok)throw Error('Imagen no disponible');const blob=await response.blob();if(!/^image\/(jpeg|png|webp|gif|bmp|avif)$/i.test(blob.type))throw Error('Formato no disponible');if(!current())return;url=URL.createObjectURL(blob);case192Urls.set(cacheKey,url)}
 if(!current()||!item.isConnected)return;const img=case191Node('img');img.alt=p.filename||'Fotografía';img.src=url;img.loading='lazy';const b=case191Node('button','','Ver imagen completa');b.type='button';b.onclick=()=>openCasePhoto(url);img.onclick=b.onclick;img.onerror=()=>{item.textContent='Imagen no disponible'};item.replaceChildren(img,b)
 }catch(_){item.textContent='Imagen no disponible';delete item.dataset.photo}
 }}
 }catch(_){}finally{case192MediaBusy=false}
}
const case192Live=liveChat;liveChat=async function(){await case192Live();await case192Media()};
const case192Open=openChat;openChat=async function(id){await case192Open(id);if($('case191Workspace'))await liveChat()};
document.addEventListener('DOMContentLoaded',()=>{const host=$('content');if(host)new MutationObserver(()=>{if(!$('case191Workspace')){case192ClearMedia();case192MediaScope=''}}).observe(host,{childList:true})});

'''
    marker='\n})();'
    if marker in js:
        head, tail = js.rsplit(marker, 1)
        return head + '\n' + patch + marker + tail
    return js + '\n' + patch


@router.get('/dashboard', response_class=HTMLResponse)
def dashboard_email_milestone():
    return HTMLResponse(_html(), headers={'Cache-Control':'no-store, no-cache, must-revalidate, max-age=0'})


@router.get('/dashboard.js')
def dashboard_email_milestone_js():
    return Response(_js(), media_type='application/javascript', headers={'Cache-Control':'no-store, no-cache, must-revalidate, max-age=0'})
