import re

from fastapi import APIRouter, Depends, HTTPException, File, Form, UploadFile
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth import get_current_user, require_operator, SUPER_ADMIN_USERNAME
from ..database import get_db
from ..models import AuditLog, Conversation, Message, SupportTicket, User
from ..services import case_report_runtime_patch  # noqa: F401
from . import dashboard_image_gallery_patch, image_evidence_listo_patch, image_evidence_patch

router = APIRouter(tags=['dashboard-ui-email-milestone'])
router.include_router(image_evidence_listo_patch.router)
router.include_router(image_evidence_patch.router)
UI_VERSION = '2026.12.11-207'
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
    html=html.replace('</head>', '''
<style id="history192Style">
.ps-main:has(#history192)>:not(.ps-topbar):not(#content):not(#globalMsg){display:none!important}
.ps-main:has(#history192) #content.card{background:transparent!important;border:0!important;padding:0!important;box-shadow:none!important}
#history192{display:grid;gap:14px;color:var(--ps-text,#edf6ff)}#history192 h2{margin:0!important;font-size:24px!important}#history192>input{max-width:620px}
.history192-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(280px,100%),1fr));gap:17px}
#tickets193Workspace{display:grid;gap:17px;margin-top:14px}
#tickets193Workspace .history192-card{display:grid;gap:17px;text-align:left!important;padding:20px!important;background:linear-gradient(140deg,#122f49,#0c2237)!important;border:1px solid #295171!important;border-radius:15px!important;color:#edf6ff!important;width:100%!important;margin:0!important;min-width:0}
#tickets193Workspace .history192-card:hover{border-color:#2196ff!important}
#tickets193Workspace [hidden]{display:none!important}
.tickets193-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(420px,100%),1fr));gap:17px;align-items:stretch}
.tickets193-grid>[data-ticket-id]{display:flex!important;flex-direction:column;gap:10px;min-width:0;overflow-wrap:anywhere;padding:20px!important;margin:0!important;background:linear-gradient(140deg,#122f49,#0c2237)!important;border:1px solid #295171!important;border-radius:15px!important}
.tickets193-grid>[data-ticket-id] .toolbar{display:flex;flex-wrap:wrap;gap:8px}
.tickets193-grid>[data-ticket-id] .toolbar button{width:auto!important;flex:0 1 auto;max-width:100%;white-space:normal}
.tickets193-grid>[data-ticket-id] .ticket-status-card{margin:0!important;min-width:0}
.tickets193-grid>[data-ticket-id] input,.tickets193-grid>[data-ticket-id] select,.tickets193-grid>[data-ticket-id] textarea{min-width:0;max-width:100%}
.tickets193-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.tickets193-head button{width:auto!important}
#content:has(#tickets193Workspace) #dashOverview{display:none!important}

#history192 .history192-card{display:grid;gap:17px;text-align:left!important;padding:20px!important;background:linear-gradient(140deg,#122f49,#0c2237)!important;border:1px solid #295171!important;border-radius:15px!important;min-width:0;width:100%!important;margin:0!important;color:#edf6ff!important}
#history192 .history192-card:hover{border-color:#2196ff!important;filter:brightness(1.08)}
.history192-head{display:flex;gap:13px;align-items:center}.history192-logo{width:52px;height:52px;border-radius:12px;display:grid;place-items:center;font-size:20px;font-weight:800;color:white;flex-shrink:0}
.history192-label{display:grid;gap:4px}.history192-label strong{font-size:17px}.history192-label small,.history192-metrics small{color:#9eb8d0;font-size:12px}
.history192-metrics{display:grid;grid-template-columns:1fr 1fr;gap:12px;border-top:1px solid #294762;padding-top:15px}.history192-metrics>div{display:grid;gap:4px}.history192-metrics b{font-size:27px}.history192-metrics .open b{color:#f2b940}.history192-metrics .closed b{color:#42d6a0}
.history192-link{background:#153957;border-radius:8px;padding:10px 12px;color:#d9ebfc;font-size:13px}
.history192-company-head{display:flex;align-items:center;gap:12px}.history192-company-head button{width:auto!important}.history192-cases{display:grid;gap:12px}.history192-cases .row[data-conv]{border:1px solid #295171!important;border-radius:12px!important;padding:15px!important;margin:0!important;background:#0d2439!important}.history192-cases [hidden]{display:none!important}
.history192-cases.history192-case-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(420px,100%),1fr));gap:17px;align-items:stretch}
.requests196-workspace{display:grid;gap:17px;margin-top:14px}
.requests196-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(420px,100%),1fr));gap:17px;align-items:stretch}
.requests196-grid>[data-conv]{display:flex!important;flex-direction:column;gap:10px;min-width:0;overflow-wrap:anywhere;text-align:left;padding:20px!important;margin:0!important;background:linear-gradient(140deg,#122f49,#0c2237)!important;border:1px solid #295171!important;border-radius:15px!important}
.requests196-grid>[data-conv] .open-request-chat{width:100%!important;margin-top:auto!important;background:#153957!important;text-align:left!important;border-radius:8px!important;padding:11px 12px!important}
.requests196-grid>[data-conv] button:not(.open-request-chat){align-self:flex-start;width:auto!important;max-width:100%}
.requests196-grid>[hidden]{display:none!important}
.requests196-title{display:flex;gap:12px;align-items:center;min-width:0}
.requests196-title>div{min-width:0;display:grid;gap:4px}
.requests196-title strong{font-size:16px;color:#edf6ff}
.requests196-title small{font-size:12px;color:#9eb8d0}
#content:has(#requests196Workspace) #dashOverview{display:none!important}

.history192-case-grid .history192-case-card{display:flex!important;flex-direction:column;gap:12px;min-width:0;overflow-wrap:anywhere;text-align:left;padding:20px!important;border:1px solid #295171!important;border-radius:15px!important;background:linear-gradient(140deg,#122f49,#0c2237)!important;margin:0!important}
.history192-case-card .history192-case-title{display:flex;gap:12px;align-items:center;min-width:0}
.history192-case-card .history192-case-title>div{min-width:0;display:grid;gap:5px}
.history192-case-card .history192-case-title strong{font-size:16px;color:#edf6ff}
.history192-case-card .history192-case-title small{color:#9eb8d0;font-size:12px}
.history192-case-card .history192-case-status{border-top:1px solid #294762;padding-top:12px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.history192-case-card .history192-case-status .badge{margin:0!important}
.history192-case-card .history192-case-status .history192-closed{color:#42d6a0}.history192-case-card .history192-case-status .history192-open{color:#f2b940}
.history192-case-card .open-chat,.history192-case-card .open-human-chat{width:100%!important;margin-top:auto!important;background:#153957!important;text-align:left!important;border:0!important;border-radius:8px!important;padding:11px 12px!important}
.history192-case-card .toolbar{flex-wrap:wrap}
.history192-case-card .toolbar button{width:auto!important}
.history192-case-card .delete-conv,.history192-case-card .delete-conversation{width:auto!important;font-size:12px!important;align-self:flex-start}
.history192-case-tools{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.history192-case-tools button{width:auto!important}
#content:has(.history192-company) #dashOverview{display:none!important}
.history192-company{display:grid;gap:17px;margin-top:14px}.history192-case-grid .ticket-status-card{margin:0!important;min-width:0}

.case192-photo{margin:8px 0;display:grid;gap:6px;max-width:100%}.case192-photo img{max-width:100%;max-height:320px;object-fit:contain;display:block;border-radius:8px;cursor:zoom-in}.case192-photo-actions{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.case192-photo-actions a{color:#a9d5fa;font-size:11px}.case192-photo-actions button{font-size:11px!important;padding:5px 8px!important}
</style></head>''', 1)
    html = re.sub(r'UI \d{4}\.\d{2}\.\d{2}-\d+', f'UI {UI_VERSION}', html)
    html = re.sub(r'/dashboard\.js\?v=[\w.\-]+', f'/dashboard.js?v={UI_VERSION}', html)
    html = html.replace('</head>', '''
<style id="companies199Style">
.ps-main:has(#companies199){min-width:0;max-width:none!important;width:100%!important;padding:16px 18px!important;box-sizing:border-box}
.ps-main:has(#companies199)>:not(.ps-topbar):not(#content):not(#globalMsg){display:none!important}
.ps-main:has(#companies199) #content.card{padding:0!important;margin:0!important;background:transparent!important;border:0!important;box-shadow:none!important;max-width:none!important;width:100%!important}
#companies199{width:100%;min-width:0;display:flex;flex-direction:column;gap:14px;color:inherit}
#companies199 *{box-sizing:border-box}
#companies199 .co199-title h2{margin:0 0 4px;font-size:24px}
#companies199 .co199-title p{margin:0;color:#9bb8d1}
#companies199 .co199-layout{display:grid;grid-template-columns:minmax(220px,25%) minmax(0,1fr);gap:12px;align-items:start;min-height:calc(100dvh - 150px)}
#companies199 .co199-sidebar,#companies199 .co199-main{min-width:0;border:1px solid #28516f;border-radius:14px;background:#0b243b}
#companies199 .co199-sidebar{position:sticky;top:12px;max-height:calc(100dvh - 120px);overflow:auto;padding:12px;display:grid;gap:10px;scrollbar-width:thin}
#companies199 .co199-heading{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
#companies199 .co199-heading h3{font-size:14px;margin:0}
#companies199 .co199-heading button,#companies199 .co199-tabs button{width:auto!important;margin:0!important;font-size:12px;padding:8px 10px}
#companies199 .co199-search{margin:0!important;width:100%;font-size:13px}
#companies199 .co199-list{display:grid;gap:7px;min-width:0}
#companies199 .co199-list .company-list-row{display:flex;flex-direction:column;gap:4px;min-width:0;margin:0}
#companies199 .co199-list button[data-company-key],#companies199 .co199-company{width:100%!important;display:flex;align-items:center;text-align:left;gap:10px;padding:10px!important;margin:0!important;min-width:0;border-radius:9px!important}
#companies199 .co199-list [data-company-key] b,#companies199 .co199-list [data-company-key] .muted{overflow-wrap:anywhere}
#companies199 .co199-list .delete-empty-company{width:auto!important;align-self:flex-end;font-size:10px;padding:4px 8px;margin:0!important}
#companies199 .co199-avatar{display:grid;place-items:center;width:34px;height:34px;flex:none;background:#194d7c;color:#bfe0ff;border-radius:8px;font-size:13px;font-weight:800}
#companies199 .co199-name{flex:1;min-width:0;display:grid;gap:3px;overflow-wrap:anywhere}
#companies199 .co199-name small{color:#a4bcd0;font-size:11px}
#companies199 .co199-company[aria-current="true"]{border-color:#63b3ff!important;background:#164774!important}
#companies199 .co199-main{min-height:calc(100dvh - 150px);padding:16px;display:flex;flex-direction:column;gap:12px}
#companies199 .co199-main>h2{margin:0;font-size:22px}
#companies199 .co199-main>.two{grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
#companies199 .co199-main>.card,#companies199 .co199-main>.two,#companies199 .co199-main>#treeVisual{width:100%;min-width:0;margin:0;max-width:none!important}
#companies199 .co199-tabs{display:flex;flex-wrap:wrap;gap:6px;border-bottom:1px solid #28516f;padding-bottom:10px}
#companies199 .co199-tabs button[aria-current="true"]{border-color:#63b3ff!important;background:#164774!important}
#companies199 .co199-main [data-co199-anchor]{scroll-margin-top:18px}
#companies199 [hidden]{display:none!important}
@media(max-width:1150px){#companies199 .co199-layout{grid-template-columns:minmax(190px,27%) minmax(0,1fr)}#companies199 .co199-main>.two{grid-template-columns:1fr}}
@media(max-width:820px){#companies199 .co199-layout{grid-template-columns:1fr;min-height:0}#companies199 .co199-sidebar{position:static;max-height:300px}#companies199 .co199-main{min-height:0;padding:12px}}

/* UI200: compact company workspace; do not scale the browser or other modules. */
.ps-main:has(#companies199){padding:10px 12px!important}
.ps-main:has(#companies199)>.ps-topbar{margin-bottom:10px!important;gap:10px!important}
.ps-main:has(#companies199) #content.card{min-height:0!important}
#companies199{gap:8px;font-size:13px;line-height:1.4}
#companies199 .co199-title h2{font-size:19px!important;margin:0 0 2px!important}
#companies199 .co199-title p{font-size:12px}
#companies199 .co199-layout{grid-template-columns:clamp(180px,20%,230px) minmax(0,1fr);gap:8px;min-height:0}
#companies199 .co199-sidebar,#companies199 .co199-main{border-radius:10px;min-height:0}
#companies199 .co199-sidebar{padding:8px;gap:6px;top:8px;max-height:calc(100dvh - 94px)}
#companies199 .co199-main{padding:10px;gap:8px}
#companies199 .co199-heading{gap:5px}
#companies199 .co199-heading h3{font-size:12px!important}
#companies199 .co199-list{gap:5px}
#companies199 .co199-list .company-list-row{gap:2px}
#companies199 .co199-list button[data-company-key],#companies199 .co199-company{padding:6px 8px!important;gap:7px;min-height:38px;line-height:1.25}
#companies199 .co199-avatar{width:27px;height:27px;font-size:11px;border-radius:6px}
#companies199 .co199-name{gap:2px}
#companies199 .co199-name strong,#companies199 .co199-name b{font-size:12px}
#companies199 .co199-name small,#companies199 .co199-name .muted{font-size:10px}
#companies199 .co199-main>h2{font-size:18px!important;margin:0!important}
#companies199 .co199-main h3{font-size:15px!important;margin:0 0 6px!important}
#companies199 .co199-main h4{font-size:13px!important;margin:8px 0 5px!important}
#companies199 .co199-main p{margin:4px 0 7px}
#companies199 .co199-main .card{padding:10px!important;margin:6px 0;border-radius:9px!important;min-width:0}
#companies199 .co199-main>.card,#companies199 .co199-main>.two{margin:0!important}
#companies199 .co199-main .two,#companies199 .co199-main .three{gap:8px}
#companies199 .co199-main .section-title,#companies199 .co199-main .toolbar{gap:6px}
#companies199 input:not([type=checkbox]):not([type=radio]):not([type=color]),#companies199 select,#companies199 textarea,#companies199 button{font-size:12px!important;line-height:1.35;padding:6px 8px!important;margin:3px 0;border-radius:7px!important}
#companies199 input[type=checkbox],#companies199 input[type=radio]{width:auto}
#companies199 .co199-main textarea:not(.nodeMessage){min-height:56px}
#companies199 .co199-main .muted,#companies199 .co199-main label{font-size:12px!important}
#companies199 .co199-main .row{padding:7px 0}
#companies199 .co199-main .badge{font-size:10px;padding:2px 6px}
#companies199 .co199-tabs{gap:4px;padding-bottom:6px}
#companies199 .co199-tabs button,#companies199 .co199-heading button{font-size:11px!important;padding:5px 7px!important;margin:0!important}
#companies199 .co199-list .delete-empty-company{font-size:10px!important;padding:3px 6px!important;margin:0!important}
#companies199 .co199-main .node{padding:9px;margin:8px 0}
#companies199 .co199-main .option{padding:6px 8px;margin:5px 0}
@media(min-width:1000px){#companies199 .co199-main>.two{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:820px){#companies199 .co199-layout{grid-template-columns:1fr;min-height:0}#companies199 .co199-sidebar{position:static;max-height:220px}#companies199 .co199-main{padding:8px}}
</style></head>''', 1)
    html = html.replace('</head>', '<style id="quick201Style">.quick201-actions{display:flex;align-items:center;gap:7px;flex-wrap:wrap;padding:9px;margin-top:10px;border:1px solid #28516f;border-radius:10px;background:#0b2239;max-width:320px}#case191Workspace .case191-left>.quick201-actions{flex:0 0 auto;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);max-width:none;min-width:0;margin:0;padding:12px;border:0;border-top:1px solid #28516f;border-radius:0;background:#0b2239}#case191Workspace .case191-left>.quick201-actions small{grid-column:1/-1}#case191Workspace .case191-left>.quick201-actions button{min-width:0;white-space:normal;font-size:12px;padding:8px 4px!important} .quick201-actions small{width:100%;color:#9abbd7}.quick201-actions button{flex:1;width:auto!important;margin:0!important;padding:7px!important}.quick201-dialog{width:min(460px,92vw);max-height:85vh;overflow:auto;background:#0b2239;color:#edf6ff;border:1px solid #32658b;border-radius:15px;padding:18px}.quick201-dialog::backdrop{background:#0009}.quick201-dialog input,.quick201-dialog select,.quick201-dialog textarea,.quick201-dialog button{box-sizing:border-box;margin:5px 0;width:100%;padding:9px}.quick201-dialog [hidden]{display:none!important}</style></head>', 1)
    html = html.replace('</head>', '<style id="quick204Style">.quick201-dialog.quick204-directory{width:min(820px,94vw);max-height:88dvh}.quick204-filters{display:grid;grid-template-columns:1fr 1fr;gap:10px}.quick204-filters label{font-size:12px;color:#b4cce0}.quick204-results{max-height:38vh;overflow:auto;padding:4px 2px;scrollbar-width:thin}.quick204-company{border:1px solid #315b7d;border-radius:12px;margin:8px 0;padding:8px;background:#102c46}.quick204-company>summary,.quick204-store>summary{cursor:pointer;padding:8px;font-weight:700;color:#d9edff}.quick204-store{margin:6px 0 4px 7px;border-left:2px solid #32658b;padding-left:6px}.quick204-person{display:flex!important;align-items:center;text-align:left;gap:12px;background:#0b2035;color:#eef8ff;border:1px solid #2c4d68;border-radius:10px}.quick204-person[aria-pressed=true]{border-color:#55b8ff;background:#153f61;box-shadow:inset 3px 0 #55b8ff}.quick204-person:hover{border-color:#55b8ff}.quick204-avatar{display:grid;place-items:center;background:#205379;color:#d1ebff;width:36px;height:36px;border-radius:50%;flex-shrink:0;font-weight:700}.quick204-person-copy{display:grid;gap:3px;min-width:0;overflow-wrap:anywhere}.quick204-person-copy small{color:#a5c3db;font-size:12px}.quick204-selected{padding:10px;margin:8px 0;background:#102f49;border-radius:9px;color:#d4eaff}.quick204-actions{display:flex;gap:8px;flex-wrap:wrap}.quick204-actions button{flex:1;min-width:120px}.quick204-composer{border-top:1px solid #315b7d;padding-top:8px}.quick204-count{font-size:12px;color:#a5c3db}.quick204-directory textarea{resize:vertical;min-height:65px}@media(max-width:540px){.quick204-filters{grid-template-columns:1fr}.quick204-results{max-height:31vh}}</style></head>', 1)
    html = html.replace('</head>', '<style id="case205Style">.case205-list{display:grid;gap:12px}.case205-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.case205-head button{width:auto!important}.case205-card{display:grid;gap:8px;background:#0b2239;border:1px solid #315b7d;border-radius:12px;padding:15px;min-width:0}.case205-card h3,.case205-card p{margin:0;overflow-wrap:anywhere}.case205-meta{display:flex;gap:8px;align-items:center;flex-wrap:wrap;color:#b4cce0;font-size:12px}.case205-state{border-radius:12px;background:#153e59;color:#bae6fd;padding:4px 9px;font-size:12px}.case205-state.closed{background:#16463b;color:#b9f5d5}.case205-history .case191-composer{display:flex;gap:12px;align-items:center;flex-wrap:wrap}.case205-new{display:grid;gap:8px;min-width:0;width:100%}.case205-new textarea{width:100%;min-height:85px;resize:vertical}</style></head>', 1)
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
function home185Inbox(filter='Todas',recipient=''){if(!recipient&&['Todas','Esperando asesor','En atención humana'].includes(filter)){home185Nav('navTickets');return}if(!home189InboxAccess){home185Nav(filter==='Esperando asesor'||filter==='Todas'?'navHelp':'navConv');return}document.dispatchEvent(new CustomEvent('phygital:open-inbox',{detail:{filter,recipient}}))}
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
  const button=document.createElement('button');button.type='button';button.className='home185-primary';button.textContent='Atender';button.textContent=r.conversation_id?'Atender':'Ver solicitud';button.onclick=()=>r.conversation_id?openChat(Number(r.conversation_id)):r.recipient?home185Inbox('Todas',r.recipient):home185Nav('navHelp');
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
  home189InboxAccess=psIsSuperAdmin()&&Boolean(d.workspace_access);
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
 content.innerHTML='<section id="phygitalHome185" aria-label="Centro de atención"><div class="home185-kpis"><button class="home185-kpi" data-home-filter="Esperando asesor"><span class="home185-icon">💬</span><strong data-home-count="waiting">—</strong><b>Esperando asesor</b><small>Ver detalles →</small></button><button class="home185-kpi" data-home-filter="En atención humana"><span class="home185-icon">👥</span><strong data-home-count="human">—</strong><b>Atención humana</b><small>Ver detalles →</small></button><button class="home185-kpi" data-home-filter="Chatbot activo"><span class="home185-icon">🤖</span><strong data-home-count="auto">—</strong><b>Chatbot activo</b><small>Ver detalles →</small></button><button class="home185-kpi" id="home185Tickets"><span class="home185-icon">🎫</span><strong data-home-count="tickets">—</strong><b>Tickets abiertos</b><small>Ver detalles →</small></button></div><div class="home185-columns"><section class="home185-panel"><div class="home185-panel-head"><h2>Solicitudes que requieren atención</h2><span class="home185-pending" id="home185Pending">Consultando</span></div><div id="home185Requests" aria-live="polite" class="home185-requests">Consultando solicitudes...</div><div class="home185-panel-footer"><button type="button" id="home185All">Ver bandeja de atención →</button></div></section><section class="home185-panel"><h2>Estado del servicio</h2><div class="home185-service"><span id="home185WA" class="home185-status off">● Consultando</span><b>WhatsApp</b></div><div class="home185-service"><span id="home185Bot" class="home185-status off">● Consultando</span><b>Chatbot</b></div><h3>Distribución de casos abiertos</h3><div id="home185Distribution"></div><div class="home185-callout">ⓘ La atención humana mantiene el chatbot bloqueado hasta que el asesor lo reactive o finalice.</div></section></div><div class="home185-footer"><span id="home185Error" role="status"></span><span>UI 2026.12.10-198</span></div></section>';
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
 const needle=query.trim().toLowerCase(),oldTop=list.scrollTop,selected=root.querySelector('.case192-company-filter')?.value||'all';
 list.replaceChildren();
 for(const row of rows){if(selected!=='all'&&String(row.company_id??'unassigned')!==selected)continue;const name=case191Name(row),number=case191Number(row);if(![name,number,row.company_name,row.state,row.status,row.id].join(' ').toLowerCase().includes(needle))continue;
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
 const layout=case191Node('div','case191-layout case191-hide-right');root.append(layout);
 const left=case191Node('aside','case191-left'),center=case191Node('section','case191-center'),right=case191Node('aside','case191-right');
 const top=case191Node('div','case191-top');top.append(case191Node('h2','','💬 Conversación de soporte'),case191Node('span','case191-muted','Expediente #'+id+' · Historial autorizado'));
 const leftHead=case191Node('div','case191-left-head'),search=case191Node('input');search.placeholder='Buscar conversación, tienda o ticket…';search.setAttribute('aria-label','Buscar conversaciones autorizadas');const companyFilter=case191Node('select','case192-company-filter');companyFilter.setAttribute('aria-label','Filtrar empresa');for(const [key,label] of [['all','Todas las empresas'],...new Map(rows.map(r=>[String(r.company_id??'unassigned'),r.company_name||'Sin marca']))]){const option=case191Node('option','',label);option.value=key;companyFilter.append(option)}companyFilter.value=String(record?.company_id??'unassigned');if(!companyFilter.value)companyFilter.value='all';leftHead.append(case191Node('h3','','Conversaciones'),companyFilter,search);
 const list=case191Node('div','case191-list');left.append(leftHead,list);
 const chatHead=case191Node('div','case191-chat-head'),identity=case191Node('div','case191-identity'),name=case191Name(record),avatar=case191Node('span','case191-avatar',name.split(/\s+/).slice(0,2).map(x=>x[0]).join('').toUpperCase());
 identity.append(case191Node('strong','',name),case191Node('small','',case191Number(record)||'Conversación #'+id));
 const details=case191Node('button','case191-icon','ⓘ');details.type='button';details.title='Mostrar datos y controles del expediente';details.setAttribute('aria-label',details.title);details.setAttribute('aria-expanded','false');details.setAttribute('aria-controls','case202Details');details.onclick=()=>{const closed=layout.classList.toggle('case191-hide-right');details.setAttribute('aria-expanded',String(!closed));details.title=closed?'Mostrar datos y controles del expediente':'Ocultar datos del expediente';details.setAttribute('aria-label',details.title)};
 if(back){back.textContent='←';back.title='Volver a conversaciones';back.setAttribute('aria-label','Volver a conversaciones');chatHead.append(back)}
 chatHead.append(avatar,identity,details);
 const status=case191Node('div','case191-chat-status');status.append(case191Node('span','','● '+(({closed:'Finalizada',human_active:'Atención humana',help_pending:'Esperando asesor',bot_paused:'Chatbot pausado',open:'Conversación abierta'})[record?.status]||'Historial del expediente')));
 const composer=case191Node('div','case191-composer');
 if(input&&send){input.placeholder='Escribe un mensaje…';send.textContent='➤ Enviar';composer.append(input,send);input.value=case191Drafts.get(String(id))||input.value;input.addEventListener('input',()=>case191Drafts.set(String(id),input.value));const original=send.onclick;send.onclick=async function(event){if(case191Sending||!input.value.trim()||typeof original!=='function')return;case191Sending=String(id);case191Drafts.delete(String(id));send.disabled=true;try{await original.call(send,event)}finally{case191Sending=null;if(input.isConnected){case191Drafts.set(String(id),input.value);send.disabled=false}}}}else composer.append(case191Node('span','case191-muted','Consulta de historial · Solo lectura'));
 center.append(chatHead,status,box,composer);
 const rightHead=case191Node('div','case191-right-head'),close=case191Node('button','case191-icon','×');close.type='button';close.title='Cerrar datos';close.onclick=()=>details.click();rightHead.append(case191Node('h3','','Ticket y cliente'),close);
 const client=case191Node('div','case191-client');for(const [label,value] of [['Empresa',record?.company_name||'Sin identificar'],['Contacto',case191Number(record)||'Por identificar'],['Conversación','#'+id]]){const field=case191Node('div','case191-field');field.append(case191Node('small','',label),case191Node('strong','',value));client.append(field)}
 const tools=case191Node('div','case191-tools');right.id='case202Details';right.append(rightHead,client,tools);
 // Move existing live nodes, not copies. Preserve ticket tracking, case actions,
 // reply handlers, bot toggle and photographic evidence with their original rights.
 const excluded=new Set([back,input,send,box]);
 for(const node of old){if(excluded.has(node)||node===root||node.id==='quick201Actions')continue;if(node.tagName==='H2'&&node.textContent.trim()==='Chat')continue;
  if(node.tagName==='DIV'&&!node.querySelector('button,input,select,textarea,.card')&&node.children.length===1&&node.firstElementChild?.tagName==='B'&&!node.className)continue;
  tools.append(node);
 }
 layout.append(left,center,right);root.prepend(top);host.replaceChildren(root);
 quick201Install();
 search.oninput=companyFilter.onchange=()=>case191Filter(root,rows,id,search.value);case191Filter(root,rows,id);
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
 if(typeof MutationObserver==='function'){const watcher=new MutationObserver(()=>{if(!root.isConnected){for(const url of root.case192Urls||[])URL.revokeObjectURL(url);watcher.disconnect()}});watcher.observe($('content'),{childList:true})}
 await liveChat();
};
const _case191LiveChat=liveChat;
liveChat=async function(){
 const root=$('case191Workspace');if(!root)return _case191LiveChat();
 const box=$('chatBox'),id=Number(root.dataset.conversation),token=localStorage.getItem(TK);if(case191RefreshBusy||!case191Current(id,box))return;
 case191RefreshBusy=true;
 try{
  const msgs=await api('/api/conversaciones/'+id+'/mensajes');
  let photos=[];try{photos=await api('/api/conversaciones/'+id+'/fotografias')}catch(_){}
  if(!case191Current(id,box)||localStorage.getItem(TK)!==token||$('case191Workspace')!==root)return;
  const signature=JSON.stringify([msgs,photos]);if(root.dataset.messageSignature===signature)return;root.dataset.messageSignature=signature;
  const nearBottom=box.scrollHeight-box.scrollTop-box.clientHeight<80,top=box.scrollTop;
  const old=new Map([...box.children].filter(x=>x.dataset.messageKey).map(x=>[x.dataset.messageKey,x]));
  const nodes=msgs.map((m,i)=>{const key=JSON.stringify([m.id??i,m.direction,m.body,m.created_at,m.sender,m.delivery?.delivery_status,photos.filter(p=>Number(p.message_id)===Number(m.id)).map(p=>p.id)]);if(old.has(key))return old.get(key);const bubble=case191Node('div','bubble '+(m.direction==='inbound'?'in':'out'));bubble.dataset.messageKey=key;bubble.append(case191Node('b','',m.direction==='inbound'?'Cliente':m.sender||'Bot'),case191Node('div','',m.body||''),case191Node('div','muted',history192Date(m.created_at)));const linked=photos.filter(p=>Number(p.message_id)===Number(m.id));for(const photo of linked)bubble.insertBefore(case192Photo(root,photo,box,id),bubble.querySelector('.muted'));if(!linked.length&&/(imagen recibida|foto recibida|fotografía recibida|fotografía detectada)/i.test(m.body||'')){bubble.insertBefore(case191Node('small','case191-muted','Imagen no disponible en este mensaje'),bubble.querySelector('.muted'));if(desk205Record?.id===id&&desk205Record.can_import_web_photo&&m.direction==='inbound'){const recover=case191Node('button','','Vincular foto de WhatsApp Web');recover.type='button';recover.onclick=()=>desk207Recover(root,desk205Record,m);bubble.append(recover)}}if(m.direction==='outbound'&&m.delivery?.delivery_status)bubble.append(case191Node('div','delivery-state','Estado: '+m.delivery.delivery_status));return bubble});
  if(!nodes.length)nodes.push(case191Node('div','muted','Sin mensajes.'));
  const keep=new Set(nodes);for(const node of [...box.children])if(!keep.has(node)){for(const img of node.querySelectorAll('img'))if(root.case192Urls?.delete(img.src))URL.revokeObjectURL(img.src);node.remove()}nodes.forEach((node,i)=>{if(box.children[i]!==node)box.insertBefore(node,box.children[i]||null)});
  box.scrollTop=nearBottom?box.scrollHeight:top;
 }catch(_){}finally{case191RefreshBusy=false}
};


/* UI192: company cards and scoped history. */
let history192Generation=0,history192Company='all',history192Busy=false;
function history192Date(value){if(!value)return '';const raw=String(value),date=new Date(/^\d{4}-\d\d-\d\dT/.test(raw)&&!/(Z|[+-]\d\d:\d\d)$/.test(raw)?raw+'Z':raw);return Number.isNaN(date.getTime())?raw:date.toLocaleString('es-MX',{dateStyle:'short',timeStyle:'short'})}
function history192Card(company,open){
 const b=case191Node('button','history192-card');b.type='button';
 const head=case191Node('div','history192-head'),logo=case191Node('span','history192-logo',company.key==='all'?'▦':company.key==='SM'?'SM':String(company.name||'?').slice(0,2).toUpperCase());
 const brand=String(company.name||'').toUpperCase();logo.style.background=brand.includes('COPPEL')?'#a68b24':brand.includes('IQOS')?'#148e91':'#23578b';
 const label=case191Node('div','history192-label');label.append(case191Node('strong','',company.name),case191Node('small','',company.total+' conversaciones'));head.append(logo,label);
 const metrics=case191Node('div','history192-metrics');
 for(const [title,value,cls] of [['Abiertas',company.open,'open'],['Finalizadas',company.closed,'closed']]){const item=case191Node('div',cls);item.append(case191Node('b','',String(value)),case191Node('small','',title));metrics.append(item)}
 b.append(head,metrics,case191Node('span','history192-link','Ver conversaciones →'));b.onclick=open;return b
}
async function history192Cards(){
 case191Remember();const generation=++history192Generation,token=localStorage.getItem(TK),host=$('content');if(!host)return;
 LIVE_VIEW='conv';LIVE_CHAT_ID=null;history192Company='all';
 const root=case191Node('section','history192');root.id='history192';const title=case191Node('h2','','Historial de conversaciones'),subtitle=case191Node('p','case191-muted','Selecciona una empresa para consultar sus conversaciones.');
 const search=case191Node('input');search.placeholder='Buscar empresa…';search.setAttribute('aria-label','Buscar empresa');
 const grid=case191Node('div','history192-grid');root.append(title,subtitle,search,grid);host.replaceChildren(root);markDashboardNavActive('navConv');
 try{
  const rows=await api('/api/conversation-history/companies');
  if(generation!==history192Generation||!root.isConnected||token!==localStorage.getItem(TK))return;
  const all={id:'all',key:'all',name:'Todas las empresas',total:0,open:0,closed:0};
  for(const c of rows){for(const k of ['total','open','closed'])all[k]+=Number(c[k]||0)}
  const render=()=>{grid.replaceChildren();for(const c of [...rows,all]){if(!String(c.name).toLowerCase().includes(search.value.trim().toLowerCase()))continue;grid.append(history192Card(c,()=>history192OpenCompany(c)))}if(!grid.children.length)grid.append(case191Node('p','case191-muted','No hay empresas coincidentes.'))};
  render();search.oninput=render;
 }catch(e){if(root.isConnected)grid.textContent='No se pudo consultar el historial: '+e.message}
}
const _history192Conv=typeof conv==='function'?conv:null;
async function history192OpenCompany(company){
 if(!_history192Conv)return;
 const generation=++history192Generation,token=localStorage.getItem(TK);
 history192Company=company.id===null?'unassigned':company.id;
 await _history192Conv(company.id==='all'||company.id===null?null:company.id);
 if(generation!==history192Generation||!['conv','conversations'].includes(LIVE_VIEW)||token!==localStorage.getItem(TK))return;
 const host=$('content');if(!host)return;
 const rows=[...host.querySelectorAll('[data-conv]')].filter(n=>n.matches('.row')||n.querySelector('.open-chat'));
 if(company.id===null){try{const scoped=await api('/api/conversaciones');if(generation!==history192Generation||!['conv','conversations'].includes(LIVE_VIEW))return;const ids=new Set(scoped.filter(x=>x.company_id==null).map(x=>String(x.id)));for(const row of rows)if(!ids.has(String(row.dataset.conv)))row.remove()}catch(e){err(e.message);return}}
 const root=case191Node('section','history192 history192-company'),head=case191Node('div','history192-company-head'),back=case191Node('button','','← Empresas'),search=case191Node('input');
 back.type='button';back.onclick=history192Cards;search.placeholder='Buscar conversación o ticket…';head.append(back,case191Node('h2','',company.name));root.append(head,case191Node('p','case191-muted','Conversaciones recientes de esta selección · hasta 200 registros.'),search);
 const list=case191Node('div','history192-cases history192-case-grid'),tools=case191Node('div','history192-case-tools');
 // Keep the actual original controls and event handlers. Extract rows from the old full-width wrapper.
 const liveRows=rows.filter(n=>n.isConnected&&!rows.some(parent=>parent!==n&&parent.contains(n)));
 const existingText=host.innerText;
 for(const b of host.querySelectorAll('button'))if(!liveRows.some(row=>row.contains(b))&&b.textContent.trim()==='Tickets')tools.append(b);
 let records=[];try{records=await cachedApi('/api/conversaciones'+(company.id!=null&&company.id!=='all'?'?company_id='+encodeURIComponent(company.id):''))}catch(_){}
 if(generation!==history192Generation||!['conv','conversations'].includes(LIVE_VIEW)||token!==localStorage.getItem(TK))return;
 const byId=new Map((Array.isArray(records)?records:[]).map(r=>[String(r.id),r]));
 for(const row of liveRows){
  if(!row.isConnected)continue;
  const record=byId.get(String(row.dataset.conv));
  const title=case191Node('div','history192-case-title'),logo=case191Node('span','history192-logo'),label=case191Node('div');
  const number=record?case191Number(record):'',name=record?.customer_name||record?.contact_name||number||record?.company_name||company.name||'Conversación';
  logo.textContent=String(name).replace(/^\+/,'').slice(0,2).toUpperCase();
  logo.style.background=String(record?.company_name||company.name).toUpperCase().includes('COPPEL')?'#a68b24':String(record?.company_name||company.name).toUpperCase().includes('IQOS')?'#148e91':'#23578b';
  label.append(case191Node('strong','',name),case191Node('small','',number&&name!==number?number+' · '+(record?.company_name||company.name):(record?.company_name||company.name)+' · Conversación #'+row.dataset.conv));title.append(logo,label);
  row.classList.add('history192-case-card');row.dataset.historySearch=row.textContent+' '+name+' '+number;
  if(record){
   // The old plain company/identifier/status nodes are display-only. Keep evidence, ticket summaries and all controls.
   const firstBold=[...row.children].find(n=>n.tagName==='B');
   if(firstBold&&firstBold===row.firstElementChild){
    for(let n=row.firstChild;n;){const following=n.nextSibling;if(n.nodeType===1&&(n.tagName==='DIV'||n.tagName==='BUTTON'))break;n.remove();n=following}
    const first=row.firstElementChild;if(first&&first.tagName==='DIV'&&!first.querySelector('button,input,a,select')&&!first.className)first.remove();
   }
   const status=case191Node('div','history192-case-status'),closed=record.status==='closed';
   status.append(case191Node('strong',closed?'history192-closed':'history192-open',({closed:'Finalizada',open:'Abierta',human_active:'En atención',help_pending:'Esperando asesor',bot_paused:'Chatbot pausado'})[record.status]||String(record.status||'Sin estado')),case191Node('span','badge',record.known_contact?'Contacto registrado':'No agregado'));
   row.prepend(title,status);
  }else row.prepend(title);
  for(const b of row.querySelectorAll('.open-chat,.open-human-chat'))b.textContent='Abrir chat →';
  list.append(row);
 }
 if(!list.children.length)list.append(case191Node('p','case191-muted',/no hay/i.test(existingText)?existingText:'No hay conversaciones en esta selección.'));
 if(tools.children.length)root.append(tools);root.append(list);host.replaceChildren(root);
 search.oninput=()=>{const q=search.value.trim().toLowerCase();for(const row of liveRows)if(row.isConnected)row.hidden=!(row.dataset.historySearch+' '+row.textContent).toLowerCase().includes(q)};
}
if(_history192Conv){conv=async function(companyId=null){if(companyId==null)return history192Cards();return history192OpenCompany({id:companyId,name:'Conversaciones de la empresa'})}}
function case192Photo(root,photo,box,id){
 const holder=case191Node('div','case192-photo'),status=case191Node('small','case191-muted','Cargando fotografía…');holder.append(status);
 const token=localStorage.getItem(TK);let objectUrl='';
 async function load(){
  try{
   const response=await fetch('/api/tickets/'+photo.ticket_id+'/adjuntos/'+photo.id,{headers:headers(),cache:'no-store'});
   if(!response.ok)throw Error('No disponible');const blob=await response.blob();
   if(!case191Current(id,box)||!holder.isConnected||localStorage.getItem(TK)!==token)return;
   if(!['image/jpeg','image/png','image/webp','image/gif'].includes(blob.type))throw Error('Formato no disponible');
   objectUrl=URL.createObjectURL(blob);(root.case192Urls??=new Set()).add(objectUrl);
   const img=case191Node('img');img.src=objectUrl;img.alt='Fotografía del cliente';img.loading='lazy';img.onclick=()=>openCasePhoto(objectUrl);
   const actions=case191Node('div','case192-photo-actions'),expand=case191Node('button','','Ampliar'),download=case191Node('a','','Descargar');
   expand.type='button';expand.onclick=()=>openCasePhoto(objectUrl);download.href=objectUrl;download.download=photo.filename||'evidencia.jpg';actions.append(expand,download);holder.replaceChildren(img,actions);
  }catch(e){if(holder.isConnected){status.textContent='Imagen no disponible';const retry=case191Node('button','','Reintentar');retry.type='button';retry.onclick=()=>{retry.remove();status.textContent='Cargando fotografía…';load()};holder.append(retry)}}
 }
 queueMicrotask(load);return holder
}


/* UI193: apply company cards to the actual Tickets navigation, preserve all original ticket controls. */
let tickets193Selection=null,tickets193Generation=0;
const tickets193Original=typeof ticketsView==='function'?ticketsView:null;
if(tickets193Original){
 ticketsView=async function(...args){
  const generation=++tickets193Generation,token=localStorage.getItem(TK);
  const result=await tickets193Original(...args);
  const host=$('content');if(!host||generation!==tickets193Generation||token!==localStorage.getItem(TK)||LIVE_VIEW!=='tickets')return result;
  const candidates=[...host.querySelectorAll('[data-ticket-id]')],rows=candidates.filter(n=>!candidates.some(p=>p!==n&&p.contains(n)));
  if(!rows.length)return result;
  // Only regroup tickets already rendered and authorized by the existing view.
  let data;try{data=await api('/api/tickets')}catch(_){return result}
  if(generation!==tickets193Generation||token!==localStorage.getItem(TK)||LIVE_VIEW!=='tickets'||!rows.every(n=>n.isConnected&&host.contains(n)))return result;
  if(!Array.isArray(data))return result;
  const records=new Map(data.map(t=>[String(t.id),t]));
  const entries=rows.map(row=>({row,record:records.get(String(row.dataset.ticketId))}));
  if(entries.some(e=>!e.record))return result;
  const groups=new Map();
  for(const entry of entries){
   const t=entry.record,key=String(t.company_id??'unassigned');
   if(!groups.has(key))groups.set(key,{key,name:t.company_name||'Sin empresa',total:0,open:0,closed:0,entries:[]});
   const g=groups.get(key);g.entries.push(entry);g.total++;if(t.status==='closed')g.closed++;else g.open++;
  }
  const all={key:'all',name:'Todos los tickets',total:entries.length,open:0,closed:0,entries};
  for(const g of groups.values()){all.open+=g.open;all.closed+=g.closed}
  const choices=[...groups.values(),all];
  const root=case191Node('section','tickets193-workspace');root.id='tickets193Workspace';
  const title=case191Node('div','tickets193-head'),back=case191Node('button','','← Empresas'),heading=case191Node('h2','','Tickets por empresa');
  back.type='button';title.append(back,heading);
  const search=case191Node('input');search.placeholder='Buscar empresa…';search.setAttribute('aria-label','Buscar tickets o empresas');
  const companies=case191Node('div','history192-grid'),grid=case191Node('div','tickets193-grid');
  root.append(title,search,companies,grid);
  // Insert in the original list location: keep refresh, title, filters, and other controls intact.
  rows[0].parentNode.insertBefore(root,rows[0]);for(const {row} of entries)grid.append(row);
  function draw(){
   const chosen=choices.find(c=>c.key===tickets193Selection),q=search.value.trim().toLowerCase();
   back.hidden=!chosen;companies.hidden=!!chosen;grid.hidden=!chosen;
   heading.textContent=chosen?chosen.name+' · Tickets':'Tickets por empresa';
   search.placeholder=chosen?'Buscar ticket, tienda o estado…':'Buscar empresa…';
   if(chosen){
    const active=new Set(chosen.entries);
    for(const e of entries){const t=e.record;e.row.hidden=!active.has(e)||!([t.code,t.company_name,t.store_name,t.status,t.subject,t.description,e.row.textContent].join(' ').toLowerCase().includes(q))}
   }else{
    companies.replaceChildren();
    for(const g of choices){
     if(!g.name.toLowerCase().includes(q))continue;
     const card=history192Card(g,()=>{tickets193Selection=g.key;search.value='';draw()});
     const label=card.querySelector('.history192-label small');if(label)label.textContent=g.total+' tickets';
     const link=card.querySelector('.history192-link');if(link)link.textContent='Ver tickets →';
     companies.append(card);
    }
    if(!companies.children.length)companies.append(case191Node('p','case191-muted','No hay empresas coincidentes.'));
   }
  }
  back.onclick=()=>{tickets193Selection=null;search.value='';draw()};search.oninput=draw;
  if(typeof psPermissionSweep==='function')psPermissionSweep();
  draw();return result;
 };
}


/* UI196: regroup only the rendered Solicitudes rows, without changing the bot or permissions. */
let requests196Generation=0,requests196Search='',requests196Token=null,requests196Company=null;
const requests196Original=typeof help==='function'?help:null;
if(requests196Original){
 help=async function(...args){
  const generation=++requests196Generation,token=localStorage.getItem(TK);
  const previous=$('requests196Search'),hadFocus=previous&&document.activeElement===previous;
  const cursor=hadFocus?previous.selectionStart:null;
  const result=await requests196Original(...args);
  const host=$('content');
  if(!host||generation!==requests196Generation||token!==localStorage.getItem(TK)||LIVE_VIEW!=='help'||$('phygitalHome185'))return result;
  const company=String(typeof COMPANY_CONTEXT!=='undefined'?COMPANY_CONTEXT.key||'':'');
  if(token!==requests196Token||company!==requests196Company){requests196Search='';requests196Token=token;requests196Company=company}
  const rows=[...host.querySelectorAll('.row[data-conv]')].filter(row=>row.querySelector('.open-request-chat'));
  if(!rows.length||$('requests196Workspace'))return result;
  const root=case191Node('section','requests196-workspace');root.id='requests196Workspace';
  const search=case191Node('input');search.id='requests196Search';search.type='search';search.placeholder='Buscar solicitud, empresa o contacto…';search.setAttribute('aria-label','Buscar solicitudes');search.value=requests196Search;
  const grid=case191Node('div','requests196-grid'),empty=case191Node('p','case191-muted','No hay solicitudes que coincidan con la búsqueda.');empty.hidden=true;
  root.append(search,grid,empty);rows[0].parentNode.insertBefore(root,rows[0]);
  for(const row of rows){
   const brand=row.querySelector('b')?.textContent.trim()||'Solicitud';
   const raw=row.textContent;
   const logo=case191Node('span','history192-logo',brand.slice(0,2).toUpperCase());
   logo.style.background=brand.toUpperCase().includes('COPPEL')?'#a68b24':brand.toUpperCase().includes('IQOS')?'#148e91':'#23578b';
   const title=case191Node('div','requests196-title'),label=case191Node('div');
   label.append(case191Node('strong','',brand),case191Node('small','','Solicitud #'+row.dataset.conv));title.append(logo,label);
   row.prepend(title);row.dataset.requests196Search=raw+' '+row.dataset.conv;
   const open=row.querySelector('.open-request-chat');if(open)open.textContent='Abrir solicitud →';
   grid.append(row);
  }
  function draw(){requests196Search=search.value;const q=search.value.trim().toLowerCase();let count=0;
   for(const row of rows){row.hidden=!row.dataset.requests196Search.toLowerCase().includes(q);if(!row.hidden)count++}
   empty.hidden=count>0;
  }
  search.oninput=draw;draw();
  if(hadFocus&&token===requests196Token){search.focus({preventScroll:true});try{search.setSelectionRange(cursor,cursor)}catch(_){}}
  if(typeof psPermissionSweep==='function')psPermissionSweep();
  return result;
 };
}


/* UI199: companies workspace, presentation only. Keep original forms and handlers. */
let co199Opening=0,co199Busy=false;
function co199Node(tag,cls,value){const n=document.createElement(tag);if(cls)n.className=cls;if(value!==undefined)n.textContent=value;return n}
function co199Shell(host){
 const root=co199Node('section');root.id='companies199';
 const title=co199Node('div','co199-title');title.append(co199Node('h2','','Empresas'),co199Node('p','','Administra empresas, tiendas, flujos y configuraciones.'));
 const layout=co199Node('div','co199-layout'),side=co199Node('aside','co199-sidebar'),main=co199Node('section','co199-main');
 const heading=co199Node('div','co199-heading');heading.append(co199Node('h3','','Empresas registradas'));
 const search=co199Node('input','co199-search');search.type='search';search.placeholder='Buscar empresa…';search.setAttribute('aria-label','Buscar empresa');
 const list=co199Node('div','co199-list'),empty=co199Node('p','muted','No hay empresas coincidentes.');empty.hidden=true;
 side.append(heading,search,list,empty);layout.append(side,main);root.append(title,layout);
 search.oninput=()=>{const q=search.value.trim().toLowerCase();let visible=0;for(const row of list.children){row.hidden=!row.textContent.toLowerCase().includes(q);if(!row.hidden)visible++}empty.hidden=visible>0};
 return {root,heading,list,search,main,empty};
}
function co199EnhanceButton(button){
 const name=button.querySelector('b'),meta=button.querySelector('.muted');if(!name||button.querySelector('.co199-avatar'))return;
 const avatar=co199Node('span','co199-avatar',name.textContent.trim().slice(0,2).toUpperCase());
 const label=co199Node('span','co199-name');label.append(name);if(meta)label.append(meta);button.prepend(avatar,label);
}
function co199Overview(){
 const host=$('content'),original=$('companiesList');if(!host||!original||$('companies199'))return;
 const ui=co199Shell(host),nodes=[...host.children],create=$('createCompany');
 // Existing delete, create, and global configuration controls are moved, never recreated.
 for(const row of [...original.children]){const button=row.matches('[data-company-key]')?row:row.querySelector('[data-company-key]');if(button)co199EnhanceButton(button);ui.list.append(row)}
 if(!ui.list.children.length)ui.empty.hidden=false;
 const intro=co199Node('div','card');intro.append(co199Node('h3','','Selecciona una empresa'),co199Node('p','muted','Abre una empresa en el panel lateral para gestionar su información y configuración.'));
 ui.main.append(intro);
 for(const node of nodes){if(node===original||node.tagName==='H2'||node.id==='dashOverview')continue;ui.main.append(node)}
 if(create){const add=co199Node('button','','＋ Nueva empresa');add.type='button';add.onclick=()=>{$('ck')?.scrollIntoView({block:'center'});$('ck')?.focus()};ui.heading.append(add)}
 host.replaceChildren(ui.root);if(typeof psPermissionSweep==='function')psPermissionSweep();
}
function co199Tabs(main){
 const tabs=co199Node('nav','co199-tabs');tabs.setAttribute('aria-label','Secciones de empresa');
 const definitions=[['Información',/configuraci[oó]n|informaci[oó]n|identificaci[oó]n/i,'companyName'],['Tiendas',/tiendas|sucursales/i,''],['Soporte',/soporte|correos/i,'supportList'],['Flujo',/árbol|flujo/i,'treeVisual'],['Archivos',/archivos/i,'filesList'],['Configuración',/ticket|configuraci[oó]n|aprendizaje/i,'']];
 for(const [label,pattern,id] of definitions){
  let target=id?document.getElementById(id):null;
  if(!target)target=[...main.querySelectorAll('h2,h3,h4')].find(h=>pattern.test(h.textContent));
  if(!target||!main.contains(target))continue;
  target=target.closest('.card')||target;target.dataset.co199Anchor='1';
  const b=co199Node('button','',label);b.type='button';b.onclick=()=>{for(const n of tabs.children)n.removeAttribute('aria-current');b.setAttribute('aria-current','true');target.scrollIntoView({block:'start',behavior:'smooth'})};tabs.append(b)
 }
 if(tabs.children.length){tabs.firstChild.setAttribute('aria-current','true');main.prepend(tabs)}
}
function co199Panel(host,rows,key){
 if(!host||!$('backCompanies')||$('companies199'))return;
 const nodes=[...host.children],ui=co199Shell(host);
 const selected=rows.find(c=>String(c.empresa_id)===String(key));
 for(const c of rows){
  const b=co199Node('button','co199-company');b.type='button';b.setAttribute('aria-current',String(String(c.empresa_id)===String(key)));
  const name=String(c.nombre||c.empresa_id||'Empresa'),label=co199Node('span','co199-name');label.append(co199Node('strong','',name),co199Node('small','',String(c.empresa_id||'')+' · '+(c.activa===false?'Inactiva':'Activa')));
  b.append(co199Node('span','co199-avatar',name.slice(0,2).toUpperCase()),label);b.onclick=()=>{if(!co199Busy&&String(c.empresa_id)!==String(activeCompanyKey))companyPanel(c.empresa_id)};ui.list.append(b)
 }
 if(!ui.list.children.length)ui.empty.hidden=false;
 const back=$('backCompanies');if(back){back.textContent='← Administrar empresas';ui.heading.append(back)}
 for(const node of nodes){if(node===back||node.id==='dashOverview')continue;ui.main.append(node)}
 host.replaceChildren(ui.root);co199Tabs(ui.main);
 if(typeof psPermissionSweep==='function')psPermissionSweep();
}
const co199OriginalCompanies=companies;
companies=async function(...args){
 const generation=++co199Opening,token=localStorage.getItem(TK);
 const result=await co199OriginalCompanies(...args);
 if(generation===co199Opening&&token===localStorage.getItem(TK)&&LIVE_VIEW==='companies'&&$('companiesList'))co199Overview();
 return result;
};
const co199OriginalCompanyPanel=companyPanel;
companyPanel=async function(key){
 if(co199Busy)return;co199Busy=true;const generation=++co199Opening,token=localStorage.getItem(TK);
 try{
  const result=await co199OriginalCompanyPanel(key);
  if(generation!==co199Opening||token!==localStorage.getItem(TK)||LIVE_VIEW!=='companies'||String(activeCompanyKey)!==String(key)||!$('backCompanies'))return result;
  const originalBack=$('backCompanies');let rows=[];
  try{rows=await api('/api/empresas/listar')}catch(_){return result}
  if(generation===co199Opening&&token===localStorage.getItem(TK)&&LIVE_VIEW==='companies'&&$('backCompanies')===originalBack&&String(activeCompanyKey)===String(key)&&Array.isArray(rows))co199Panel($('content'),rows,key);
  return result;
 }finally{co199Busy=false}
};


/* UI201: compact quick actions, independent of the admin inbox. */
let quick201Busy=false;
function quick201Close(){document.getElementById('quick201Dialog')?.remove()}
async function quick201Open(mode){
 if(quick201Busy)return;
 quick201Busy=true;const token=localStorage.getItem(TK);
 try{
  const access=await api('/api/whatsapp-web/pilot/workspace/access');
  if(token!==localStorage.getItem(TK))return;
  if(!['admin','send'].includes(access.mode)){err('Tu usuario no tiene permiso de envío por WhatsApp.');return}
  quick201Close();
  const modal=case191Node('dialog','quick201-dialog quick204-directory');modal.id='quick201Dialog';
  const title=case191Node('h3','',mode==='contacts'?'Contactos de WhatsApp':'Nueva conversación');
  const close=case191Node('button','','Cerrar ×');close.type='button';close.onclick=quick201Close;
  const status=case191Node('p','muted',access.connected?'Selecciona un contacto autorizado.':'WhatsApp desconectado. Solicita al administrador que lo vincule.');
  status.setAttribute('role','status');
  const search=case191Node('input');search.placeholder='Buscar nombre, número, empresa, tienda, puesto o notas';search.setAttribute('aria-label','Buscar contactos');
  const select=case191Node('select');select.setAttribute('aria-label','Contacto');select.hidden=true;
  const message=case191Node('textarea');message.placeholder='Escribe el mensaje';message.maxLength=4000;
  const send=case191Node('button','','Enviar mensaje');send.type='button';send.disabled=!access.connected;
  const add=case191Node('button','','+ Registrar número nuevo');add.type='button';
  const form=case191Node('div');form.hidden=true;
  const fields={};for(const [key,label] of [['phone','Número (10 dígitos o +52)'],['name','Nombre'],['company','Empresa'],['store','Tienda'],['position','Puesto'],['notes','Notas (opcional)']]){
   const input=case191Node('input');input.placeholder=label;input.setAttribute('aria-label',label);fields[key]=input;form.append(input)
  }
  const consent=case191Node('input');consent.type='checkbox';consent.style.width='auto';
  const consentLabel=case191Node('label');consentLabel.append(consent,document.createTextNode(' El contacto autorizó recibir mensajes.'));
  const save=case191Node('button','','Registrar contacto');save.type='button';
  const back=case191Node('button','','← Volver a contactos');back.type='button';form.prepend(back);form.append(consentLabel,save);
  const existing=case191Node('div','quick203-existing');
  const filters=case191Node('div','quick204-filters'),companyFilter=case191Node('select'),storeFilter=case191Node('select');
  companyFilter.setAttribute('aria-label','Filtrar por empresa');storeFilter.setAttribute('aria-label','Filtrar por tienda');
  const companyLabel=case191Node('label','','Empresa'),storeLabel=case191Node('label','','Ubicación / tienda');companyLabel.append(companyFilter);storeLabel.append(storeFilter);filters.append(companyLabel,storeLabel);
  const count=case191Node('p','quick204-count'),results=case191Node('div','quick204-results'),selection=case191Node('div','quick204-selected','Selecciona un contacto del directorio.');
  const actions=case191Node('div','quick204-actions'),edit=case191Node('button','','Editar contacto'),remove=case191Node('button','danger','Eliminar contacto');
  edit.type=remove.type='button';actions.append(add,edit,remove);edit.hidden=remove.hidden=access.mode!=='admin';
  const composer=case191Node('div','quick204-composer');composer.append(selection,message,send);
  existing.append(search,filters,count,results,select,composer,actions);
  const originalTitle=title.textContent;let editing=null;
  const connectionStatus=access.connected?'Selecciona un contacto autorizado.':'WhatsApp desconectado. Solicita al administrador que lo vincule.';
  function switchView(register){
   existing.hidden=register;form.hidden=!register;title.textContent=register?(editing?'Editar contacto':'Registrar número nuevo'):originalTitle;
   status.textContent=register?(editing?'Actualiza los datos del contacto.':'Completa los datos del nuevo contacto.'):connectionStatus;
   modal.scrollTop=0;
   if(register)(editing?fields.name:fields.phone).focus();else search.focus();
  }
  function resetForm(){editing=null;fields.phone.disabled=false;consentLabel.hidden=false;consent.checked=false;save.textContent='Registrar contacto';for(const field of Object.values(fields))field.value=''}
  add.onclick=()=>{resetForm();switchView(true)};
  back.onclick=()=>{if(!save.disabled){resetForm();switchView(false)}};
  modal.addEventListener('cancel',event=>{event.preventDefault();quick201Close()});
  modal.append(title,close,status,existing,form);document.body.append(modal);modal.showModal();
  let rows=[],selectedId='',sendingNow=false;
  const companyOf=c=>String(c.company||'Sin empresa').trim()||'Sin empresa',storeOf=c=>String(c.store||'Sin tienda').trim()||'Sin tienda';
  const norm=value=>String(value||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
  function options(node,values,all){const old=node.value;node.replaceChildren();const first=case191Node('option','',all);first.value='';node.append(first);for(const v of [...new Set(values)].sort((a,b)=>a.localeCompare(b,'es'))){const option=case191Node('option','',v);option.value=v;node.append(option)}if([...node.options].some(o=>o.value===old))node.value=old}
  function updateSelection(){
   const c=rows.find(x=>String(x.id)===selectedId);select.value=c?selectedId:'';
   selection.textContent=c?[c.name,'+'+c.phone,companyOf(c),storeOf(c)].join(' · '):'Selecciona un contacto del directorio.';
   for(const button of results.querySelectorAll('[data-contact-id]'))button.setAttribute('aria-pressed',String(button.dataset.contactId===selectedId));
   send.disabled=sendingNow||!access.connected||!c;edit.disabled=remove.disabled=sendingNow||!c;
  }
  function draw(){
   options(companyFilter,rows.map(companyOf),'Todas las empresas');
   const companyRows=rows.filter(c=>!companyFilter.value||companyOf(c)===companyFilter.value);
   options(storeFilter,companyRows.map(storeOf),'Todas las tiendas');
   const q=norm(search.value.trim()),visible=companyRows.filter(c=>(!storeFilter.value||storeOf(c)===storeFilter.value)&&norm([c.name,c.phone,c.company,c.store,c.position,c.notes].join(' ')).includes(q));
   const oldTop=results.scrollTop,collapsed=new Set([...results.querySelectorAll('details:not([open])')].map(n=>n.dataset.group));
   results.replaceChildren();select.replaceChildren();const blank=case191Node('option','','Selecciona un contacto');blank.value='';select.append(blank);
   for(const c of rows){const option=case191Node('option','',c.name||c.phone);option.value=String(c.id);select.append(option)}
   const companies=new Map();for(const c of visible){const name=companyOf(c),store=storeOf(c);if(!companies.has(name))companies.set(name,new Map());const stores=companies.get(name);if(!stores.has(store))stores.set(store,[]);stores.get(store).push(c)}
   for(const [name,stores] of [...companies].sort((a,b)=>a[0].localeCompare(b[0],'es'))){
    const group=case191Node('details','quick204-company');group.dataset.group=JSON.stringify([name]);group.open=!!q||!collapsed.has(group.dataset.group);
    group.append(case191Node('summary','',name+' · '+[...stores.values()].reduce((n,v)=>n+v.length,0)+' contactos'));
    for(const [store,contacts] of [...stores].sort((a,b)=>a[0].localeCompare(b[0],'es'))){
     const section=case191Node('details','quick204-store');section.dataset.group=JSON.stringify([name,store]);section.open=!!q||!collapsed.has(section.dataset.group);section.append(case191Node('summary','',store+' · '+contacts.length));
     for(const c of contacts){const b=case191Node('button','quick204-person');b.type='button';b.dataset.contactId=String(c.id);const label=case191Node('span','quick204-person-copy'),name=String(c.name||'Contacto');label.append(case191Node('strong','',name),case191Node('small','','+'+c.phone+(c.position?' · '+c.position:'')),case191Node('small','','Contacto activo'+(c.notes?' · '+c.notes:'')));b.append(case191Node('span','quick204-avatar',name.split(/\s+/).slice(0,2).map(v=>v[0]).join('').toUpperCase()),label);b.onclick=()=>{if(sendingNow)return;selectedId=String(c.id);updateSelection();status.textContent=access.connected?'Contacto seleccionado. Escribe tu mensaje.':'Contacto seleccionado. WhatsApp desconectado.'};section.append(b)}
     group.append(section)
    }
    results.append(group)
   }
   if(!visible.length)results.append(case191Node('p','muted','No hay contactos coincidentes.'));
   count.textContent=visible.length+' de '+rows.length+' contactos · '+companies.size+' empresas';
   if(!visible.some(c=>String(c.id)===selectedId))selectedId='';
   updateSelection();results.scrollTop=oldTop;
  }
  async function reload(){const d=await api('/api/whatsapp-web/pilot/workspace/directory');if(!modal.isConnected||token!==localStorage.getItem(TK))return;rows=d.contacts||[];draw()}
  search.oninput=draw;companyFilter.onchange=()=>{storeFilter.value='';draw()};storeFilter.onchange=draw;
  edit.onclick=()=>{if(access.mode!=='admin'||sendingNow)return;const c=rows.find(x=>String(x.id)===selectedId);if(!c)return;resetForm();editing=c;for(const [key,field] of Object.entries(fields))field.value=c[key]||'';fields.phone.disabled=true;consentLabel.hidden=true;save.textContent='Guardar cambios';switchView(true)};
  remove.onclick=async()=>{if(access.mode!=='admin'||sendingNow)return;const c=rows.find(x=>String(x.id)===selectedId);if(!c)return;const confirmation=window.prompt('Eliminar '+c.name+' del directorio de WhatsApp. Se conservará su historial. Escribe ELIMINAR.');if(confirmation!=='ELIMINAR')return;sendingNow=true;updateSelection();try{await api('/api/whatsapp-web/pilot/directory/contact/'+encodeURIComponent(c.phone)+'/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({confirmation})});selectedId='';await reload();status.textContent='Contacto eliminado del directorio; historial conservado.'}catch(e){status.textContent=e.message}finally{sendingNow=false;updateSelection()}};
  save.onclick=async()=>{if(!editing&&!consent.checked){status.textContent='Confirma la autorización del contacto.';return}save.disabled=true;try{const data=Object.fromEntries(Object.entries(fields).map(([k,v])=>[k,v.value.trim()]));const wasEditing=!!editing;const d=await api(editing?'/api/whatsapp-web/pilot/directory/contact/'+encodeURIComponent(editing.phone):'/api/whatsapp-web/pilot/workspace/contact',{method:editing?'PUT':'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});await reload();search.value='';companyFilter.value='';storeFilter.value='';selectedId=String(d.contact.id);draw();resetForm();if(!wasEditing)message.value='';switchView(false);status.textContent=wasEditing?'Contacto actualizado.':access.connected?'Contacto registrado. Escribe el mensaje para iniciar la conversación.':'Contacto registrado. WhatsApp sigue desconectado.';message.focus()}catch(e){status.textContent=e.message}finally{save.disabled=false}};
  send.onclick=async()=>{if(sendingNow||!access.connected)return;const c=rows.find(x=>String(x.id)===selectedId),text=message.value.trim();if(!c||!text){status.textContent='Selecciona un contacto y escribe un mensaje.';return}sendingNow=true;updateSelection();try{if(token!==localStorage.getItem(TK))throw Error('Sesión cambiada');const opts={method:'POST',headers:{'Content-Type':'application/json'}};await api('/api/whatsapp-web/pilot/workspace/enroll',{...opts,body:JSON.stringify({contact_id:c.id})});if(token!==localStorage.getItem(TK)||!modal.isConnected)throw Error('Sesión cambiada');await api('/api/whatsapp-web/pilot/workspace/send',{...opts,body:JSON.stringify({recipient:c.phone,account:access.account,text})});message.value='';status.textContent='Mensaje puesto en cola. La entrega aún no está confirmada.'}catch(e){status.textContent=e.message}finally{sendingNow=false;updateSelection()}};
  updateSelection();await reload();
 }catch(e){err(e.message)}finally{quick201Busy=false}
}
function quick201Install(){
 const host=$('content');if(!host)return;
 const active=['conv','conversations','tickets','help','contacts','chat'].includes(LIVE_VIEW)&&!$('phygitalHome185')&&!$('phygitalWhatsAppWorkspace');
 let box=$('quick201Actions');
 if(!active||!localStorage.getItem(TK)){box?.remove();return}
 const left=host.querySelector('#case191Workspace .case191-left');
 if(LIVE_VIEW==='chat'&&!left){box?.remove();return}
 const target=left||host;
 if(box){if(box.parentElement!==target)target.append(box);return}
 box=case191Node('div','quick201-actions');box.id='quick201Actions';
 const title=case191Node('small','','Acciones rápidas'),add=case191Node('button','','+ Nuevo'),contactsButton=case191Node('button','','Contactos');
 add.type=contactsButton.type='button';add.onclick=()=>quick201Open('new');contactsButton.onclick=()=>quick201Open('contacts');box.append(title,add,contactsButton);
 target.append(box);
}
document.addEventListener('DOMContentLoaded',()=>{const host=$('content');if(host)new MutationObserver(quick201Install).observe(host,{childList:true,subtree:true});quick201Install()});
document.addEventListener('click',e=>{if(e.target.closest?.('#logoutBtn,.ps-side .nav button'))quick201Close()},true);


/* UI205: separate active tickets and read-only closed history. */
let desk205Gen=0,desk205ChatGen=0,desk205Record=null,desk205Rows=[],desk205Selection={active:null,closed:null};
const desk205Url='/api/case-desk';
function desk205Nav(bucket){markDashboardNavActive(bucket==='closed'?'navConv':'navTickets')}
function desk205Label(r){return r.bucket==='closed'?'Cerrado':r.advisor_status==='new'?'Pendiente de asesor':r.advisor_status==='reviewing'?'En atención humana':r.status==='help_pending'?'Pendiente de atención':['human_active','bot_paused'].includes(r.status)?'En atención':'Abierto'}
function desk206Channel(r){return r.channel==='web'?'WhatsApp Web':r.channel==='android'?'Notificaciones Android':'Canal de origen'}
function desk205Name(r){return r.customer_name||case191Number(r)||r.wa_user_id||'Contacto'}
function desk205Card(r){
 const card=case191Node('article','case205-card'),meta=case191Node('div','case205-meta');
 meta.append(case191Node('span','case205-state'+(r.bucket==='closed'?' closed':''),desk205Label(r)),case191Node('span','',r.company_name||'Sin empresa'),case191Node('span','',r.store_name||'Sin tienda'),case191Node('span','case205-state',desk206Channel(r)));
 card.append(case191Node('h3','',r.ticket_code||'Conversación #'+r.id),meta,case191Node('strong','',desk205Name(r)));
 if(r.description)card.append(case191Node('p','',String(r.description).slice(0,240)));
 card.append(case191Node('small','muted',history192Date(r.bucket==='closed'?r.closed_at||r.updated_at:r.opened_at||r.updated_at)));
 const b=case191Node('button','',r.bucket==='closed'?'Consultar historial →':'Atender ticket →');b.type='button';b.onclick=()=>openChat(r.id);card.append(b);return card;
}
async function desk205List(bucket,companyId=null){
 const generation=++desk205Gen;++desk205ChatGen;case191Remember();const token=localStorage.getItem(TK),host=$('content');if(!host)return;
 desk205Record=null;LIVE_VIEW=bucket==='closed'?'conv':'tickets';LIVE_CHAT_ID=null;desk205Nav(bucket);desk205Selection[bucket]=companyId==null?null:String(companyId);
 const root=case191Node('section','history192 case205-list'),head=case191Node('div','case205-head'),heading=case191Node('h2','',bucket==='closed'?'Historial de conversaciones':'Tickets pendientes y en atención'),back=case191Node('button','','← Empresas'),search=case191Node('input'),grid=case191Node('div','history192-grid'),info=case191Node('p','muted','Consultando expedientes…'),refresh=case191Node('button','','Actualizar');
 root.id='case205List';back.type=refresh.type='button';back.hidden=true;search.placeholder='Buscar empresa…';head.append(back,heading,refresh);root.append(head,info,search,grid);host.replaceChildren(root);
 refresh.onclick=()=>desk205List(bucket,desk205Selection[bucket]);back.onclick=()=>{desk205Selection[bucket]=null;search.value='';draw()};
 let groups=[];
 function draw(){
  const selected=groups.find(g=>g.key===desk205Selection[bucket]),q=search.value.trim().toLowerCase();back.hidden=!selected;grid.replaceChildren();
  heading.textContent=selected?selected.name+(bucket==='closed'?' · Historial':' · Tickets'):(bucket==='closed'?'Historial de conversaciones':'Tickets pendientes y en atención');
  info.textContent=bucket==='closed'?'Expedientes cerrados · consulta y nueva solicitud.':'Casos abiertos · responde, da seguimiento y cierra cuando termines.';
  search.placeholder=selected?'Buscar folio, contacto o tienda…':'Buscar empresa…';
  if(selected){for(const row of selected.rows){if([row.ticket_code,row.company_name,row.store_name,row.wa_user_id,row.description].join(' ').toLowerCase().includes(q))grid.append(desk205Card(row))}}
  else for(const g of groups){if(!g.name.toLowerCase().includes(q))continue;const card=history192Card({key:g.key,name:g.name,total:g.rows.length,open:bucket==='active'?g.rows.length:0,closed:bucket==='closed'?g.rows.length:0},()=>{desk205Selection[bucket]=g.key;search.value='';draw()});const label=card.querySelector('.history192-label small');if(label)label.textContent=g.rows.length+(bucket==='closed'?' conversaciones cerradas':' tickets activos');const metrics=card.querySelector('.history192-metrics');if(metrics)metrics.replaceChildren(case191Node('strong','',bucket==='closed'?'Expedientes finalizados':'Pendientes / en atención'));const link=card.querySelector('.history192-link');if(link)link.textContent=bucket==='closed'?'Consultar historial →':'Ver tickets →';grid.append(card)}
  if(!grid.children.length)grid.append(case191Node('p','muted',bucket==='closed'?'No hay conversaciones cerradas en esta selección.':'No hay tickets pendientes ni en atención en esta selección.'));
 }
 try{const data=await api(desk205Url+'?bucket='+bucket);if(generation!==desk205Gen||!root.isConnected||token!==localStorage.getItem(TK))return;const rows=data.rows||[],map=new Map();for(const row of rows){const key=String(row.company_id??'unassigned');if(!map.has(key))map.set(key,{key,name:row.company_name||'Sin empresa',rows:[]});map.get(key).rows.push(row)}groups=[...map.values()].sort((a,b)=>a.name.localeCompare(b.name,'es'));groups.push({key:'all',name:bucket==='closed'?'Todo el historial':'Todos los tickets',rows});if(!groups.some(g=>g.key===desk205Selection[bucket]))desk205Selection[bucket]=null;search.oninput=draw;draw()}catch(e){if(root.isConnected)info.textContent='No se pudo consultar: '+e.message}
}
conv=async function(companyId=null){return desk205List('closed',companyId)};
ticketsView=async function(){return desk205List('active')};
const desk205Quick=quick201Install;quick201Install=function(){if($('case191Workspace')?.classList.contains('case205-history')){$('quick201Actions')?.remove();return}return desk205Quick()};
const desk205Arrange=case191Arrange;
case191Arrange=function(root,id,box,record,rows){
 if(desk205Record&&Number(desk205Record.id)===Number(id)){record={...record,...desk205Record};if(['active','closed'].includes(record.bucket))rows=desk205Rows;if(record.bucket==='closed')root.classList.add('case205-history')}
 desk205Arrange(root,id,box,record,rows);
 if(!root.isConnected||!record||!['active','closed'].includes(record.bucket))return;
 const bucket=record.bucket,back=$('backChats'),top=root.querySelector('.case191-top h2'),left=root.querySelector('.case191-left-head h3'),state=root.querySelector('.case191-chat-status'),composer=root.querySelector('.case191-composer');
 desk205Nav(bucket);if(back){back.title=bucket==='closed'?'Volver al historial':'Volver a tickets';back.onclick=()=>desk205List(bucket,desk205Selection[bucket])}
 if(top)top.textContent=bucket==='closed'?'Historial · Expediente cerrado':'Ticket en atención';if(left)left.textContent=bucket==='closed'?'Conversaciones cerradas':'Tickets activos';if(state)state.textContent='● '+desk205Label(record)+' · '+(record.ticket_code||'Conversación #'+id)+' · '+desk206Channel(record);
 if(bucket==='closed'&&composer){
  composer.replaceChildren(case191Node('span','case191-muted','Expediente cerrado · Solo lectura'));
  if(record.can_create){const create=case191Node('button','','+ Nueva solicitud / ticket');create.type='button';composer.append(create);create.onclick=()=>{
    if(composer.querySelector('.case205-new'))return;
    const form=case191Node('div','case205-new'),description=case191Node('textarea'),confirm=case191Node('button','','Crear nuevo ticket'),cancel=case191Node('button','','Cancelar'),feedback=case191Node('p','muted');description.placeholder='Describe el motivo de la nueva solicitud…';description.maxLength=4000;description.setAttribute('aria-label','Motivo de la nueva solicitud');confirm.type=cancel.type='button';form.append(case191Node('strong','','Nuevo expediente para '+desk205Name(record)),description,confirm,cancel,feedback);composer.append(form);description.focus();cancel.onclick=()=>form.remove();confirm.onclick=async()=>{const text=description.value.trim();if(!text){feedback.textContent='Escribe el motivo de la solicitud.';return}confirm.disabled=cancel.disabled=true;try{const data=await api(desk205Url+'/'+id+'/new-ticket',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({description:text})});if(!root.isConnected)return;desk205Selection.active=String(record.company_id??'unassigned');await openChat(data.conversation_id)}catch(e){feedback.textContent=e.message;confirm.disabled=cancel.disabled=false}};
   }}
 }
 if(bucket==='active'&&composer&&record.can_close){const close=case191Node('button','','Cerrar ticket');close.type='button';close.onclick=async()=>{if(!window.confirm('¿Cerrar este ticket como atendido? Pasará al historial.'))return;close.disabled=true;try{await api('/api/conversaciones/'+id+'/cerrar?resultado=resolved',{method:'POST'});if(root.isConnected)await desk205List('active',desk205Selection.active)}catch(e){err(e.message);close.disabled=false}};composer.append(close)}
};
const desk205Open=openChat;
openChat=async function(id){
 id=Number(id);if(!Number.isInteger(id)||id<=0)return;const generation=++desk205ChatGen,token=localStorage.getItem(TK);++desk205Gen;
 try{const record=await api(desk205Url+'/'+id);if(generation!==desk205ChatGen||token!==localStorage.getItem(TK))return;if(!['closed','active'].includes(record.bucket)){desk205Record=null;return desk205Open(id)}
 const list=await api(desk205Url+'?bucket='+record.bucket);if(generation!==desk205ChatGen||token!==localStorage.getItem(TK))return;desk205Record=record;desk205Rows=list.rows||[];if(record.bucket==='active')return desk205Open(id);
 // No legacy mutating actions are mounted for a closed case.
 case191Remember();LIVE_VIEW='chat';LIVE_CHAT_ID=id;const host=$('content');if(!host)return;
 const back=case191Node('button','','←');back.id='backChats';back.type='button';const box=case191Node('div','card chat');box.id='chatBox';box.append(case191Node('p','muted','Cargando mensajes…'));const meta=case191Node('div','card');meta.append(case191Node('strong','',record.ticket_code||'Expediente cerrado'),case191Node('p','muted','Cerrado: '+history192Date(record.closed_at||record.updated_at)));host.replaceChildren(back,box,meta);const root=case191Node('section','case191-workspace case205-history');root.id='case191Workspace';root.dataset.conversation=String(id);case191Arrange(root,id,box,record,desk205Rows);
 if(typeof MutationObserver==='function'){const watcher=new MutationObserver(()=>{if(!root.isConnected){for(const url of root.case192Urls||[])URL.revokeObjectURL(url);watcher.disconnect()}});watcher.observe(host,{childList:true})}await liveChat();
 }catch(e){if(generation===desk205ChatGen)err(e.message)}
};
document.addEventListener('click',e=>{const nav=e.target.closest?.('.ps-side .nav button');if(nav&&nav.id!=='navTickets'&&nav.id!=='navConv'){desk205ChatGen++;desk205Gen++;desk205Record=null}},true);


/* UI207: recover a specific image using an explicit verified selection. */
async function desk207Recover(root,record,message){
 const token=localStorage.getItem(TK),ticket=record.ticket_id;if(!ticket||!root.isConnected)return;
 const modal=case191Node('dialog','quick201-dialog quick204-directory'),title=case191Node('h3','','Vincular fotografía al ticket '+(record.ticket_code||ticket)),close=case191Node('button','','Cerrar ×'),notice=case191Node('p','muted','Confirma la identidad del contacto y revisa la foto antes de vincularla. La empresa mostrada es la del chat Web actual; puede diferir del expediente de destino.'),list=case191Node('div','quick204-results'),preview=case191Node('div'),status=case191Node('p','muted'),confirm=case191Node('button','','Confirmar y vincular');
 close.type=confirm.type='button';confirm.disabled=true;let url='',selected=null,seq=0;
 function clear(){if(url)URL.revokeObjectURL(url);url='';preview.replaceChildren();confirm.disabled=true}
 function finish(){clear();modal.remove()}
 close.onclick=finish;modal.addEventListener('cancel',e=>{e.preventDefault();finish()});
 modal.append(title,close,notice,list,preview,confirm,status);document.body.append(modal);modal.showModal();status.textContent='Consultando fotos almacenadas en Web…';
 try{
  const rows=await api('/api/tickets/'+ticket+'/web-evidence');
  if(!modal.isConnected||token!==localStorage.getItem(TK))return;
  status.textContent=rows.length?'Selecciona la fotografía que corresponde a este mensaje.':'No hay fotografías guardadas en la cuenta Web.';
  for(const row of rows){const b=case191Node('button','quick204-person'),label=case191Node('span','quick204-person-copy');b.type='button';label.append(case191Node('strong','','+'+row.recipient),case191Node('small','',row.current_company+' · '+new Date(row.at*1000).toLocaleString('es-MX')));b.append(label);list.append(b);
   b.onclick=async()=>{const generation=++seq;selected=null;clear();status.textContent='Cargando vista previa…';try{const res=await fetch('/api/tickets/'+ticket+'/web-evidence/'+row.id,{headers:headers(),cache:'no-store'});if(!res.ok)throw Error('No se pudo obtener la fotografía');const blob=await res.blob();if(generation!==seq||!modal.isConnected||token!==localStorage.getItem(TK))return;if(!['image/jpeg','image/png','image/webp','image/gif'].includes(blob.type))throw Error('Formato de fotografía no compatible');url=URL.createObjectURL(blob);const img=case191Node('img');img.src=url;img.alt='Vista previa de la fotografía';img.style.cssText='max-width:100%;max-height:300px;object-fit:contain';preview.append(img);selected=row;confirm.disabled=false;status.textContent='Verifica que esta fotografía sea la que envió el contacto del ticket.'}catch(e){if(generation===seq&&modal.isConnected)status.textContent=e.message}};
  }
  confirm.onclick=async()=>{if(!selected||token!==localStorage.getItem(TK)||!root.isConnected)return;if(!window.confirm('¿Confirmas que esta fotografía de +'+selected.recipient+' pertenece al ticket '+(record.ticket_code||ticket)+' de '+record.company_name+'?'))return;confirm.disabled=true;try{await api('/api/tickets/'+ticket+'/web-evidence',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({web_message_id:selected.id,message_id:message.id,confirmed:true})});finish();if(root.isConnected){delete root.dataset.messageSignature;await liveChat()}}catch(e){status.textContent=e.message;confirm.disabled=false}};
 }catch(e){if(modal.isConnected)status.textContent=e.message}
}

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


# Explicit administrator file inspection; existing case and WhatsApp intake remain unchanged.
from .super_admin import require_super_admin
from ..services import ai_learning, ai_media_inspection

@router.post('/api/admin-ai/inspect-media')
def admin_ai_inspect_media(file: UploadFile = File(...), analyze: bool = Form(False), user: User = Depends(require_super_admin)):
    data = file.file.read(ai_media_inspection.MAX_BYTES + 1)
    try:
        return ai_media_inspection.inspect_media(data, (file.filename or 'archivo')[:255], analyze=analyze, provider=ai_learning._provider())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

# UI205: distinguish ticket state from the chatbot's reset-to-open state.
from ..models import Company, Store, ConversationChannel, HelpRequest
from ..services.user_access import allowed_company_ids, has_permission, require_user_permission
from ..services.ticketing import ensure_ticket, ticket_code


def _desk205_query(db, user):
    require_user_permission(db, user, 'view_conversations')
    query = db.query(Conversation, SupportTicket, Company, Store).outerjoin(
        SupportTicket, SupportTicket.conversation_id == Conversation.id
    ).outerjoin(Company, Company.id == Conversation.company_id).outerjoin(
        Store, Store.id == SupportTicket.store_id
    )
    allowed = allowed_company_ids(db, user)
    if allowed is not None:
        query = query.filter(Conversation.company_id.in_(allowed))
    return query


def _desk205_record(db, user, row):
    conversation, ticket, company, store = row
    bucket = ('closed' if ticket.status == 'closed' else 'active') if ticket else (
        'closed' if conversation.status == 'closed' else 'other')
    channel = db.query(ConversationChannel).filter_by(conversation_id=conversation.id).first()
    route = channel.phone_number_id if channel and channel.phone_number_id else ''
    request = db.query(HelpRequest).filter(HelpRequest.conversation_id == conversation.id, HelpRequest.status.in_(['new','reviewing'])).order_by(HelpRequest.id.desc()).first()
    return {
        'channel': 'web' if route.startswith('web:') else 'android' if route.startswith('android:') else 'other',
        'advisor_status': request.status if request else '',
        'can_import_web_photo': bool(ticket and user.role=='admin' and user.username==SUPER_ADMIN_USERNAME),
        'id': conversation.id, 'company_id': conversation.company_id,
        'company_name': company.name if company else 'Sin empresa',
        'wa_user_id': conversation.wa_user_id, 'state': conversation.state,
        'status': 'closed' if bucket == 'closed' else conversation.status, 'bucket': bucket,
        'ticket_id': ticket.id if ticket else None,
        'ticket_code': ticket_code(ticket, company, store) if ticket else '',
        'description': ticket.description if ticket else '',
        'store_name': store.name if store else '',
        'opened_at': ticket.opened_at if ticket else None,
        'closed_at': ticket.closed_at if ticket else None,
        'updated_at': conversation.updated_at,
        'can_create': bucket == 'closed' and bool(company and company.is_active) and has_permission(db, user, 'reply_conversations'),
        'can_close': bucket == 'active' and has_permission(db, user, 'close_cases'),
    }


@router.get('/api/case-desk')
def desk205_list(bucket: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from sqlalchemy import and_, or_
    query = _desk205_query(db, user)
    if bucket == 'active':
        query = query.filter(SupportTicket.id.isnot(None), SupportTicket.status != 'closed')
    elif bucket == 'closed':
        query = query.filter(or_(SupportTicket.status == 'closed',
            and_(SupportTicket.id.is_(None), Conversation.status == 'closed')))
    else:
        raise HTTPException(status_code=422, detail='Vista de casos inválida')
    return {'rows': [_desk205_record(db, user, row) for row in query.order_by(
        Conversation.updated_at.desc(), Conversation.id.desc()).all()]}


@router.get('/api/case-desk/{conversation_id}')
def desk205_detail(conversation_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = _desk205_query(db, user).filter(Conversation.id == conversation_id).first()
    if not row:
        raise HTTPException(status_code=404, detail='Expediente no disponible')
    return _desk205_record(db, user, row)


class Desk205NewTicket(BaseModel):
    description: str


@router.post('/api/case-desk/{conversation_id}/new-ticket')
def desk205_new_ticket(conversation_id: int, data: Desk205NewTicket, user: User = Depends(require_operator), db: Session = Depends(get_db)):
    from datetime import datetime
    text = data.description.strip()
    if not text or len(text) > 4000:
        raise HTTPException(status_code=422, detail='Escribe un motivo de entre 1 y 4000 caracteres')
    row = _desk205_query(db, user).filter(Conversation.id == conversation_id).first()
    if not row:
        raise HTTPException(status_code=404, detail='Expediente no disponible')
    old = db.query(Conversation).filter(Conversation.id == conversation_id).with_for_update().first()
    if not old:
        raise HTTPException(status_code=404, detail='Expediente no disponible')
    db.refresh(old)
    prior = db.query(SupportTicket).filter(SupportTicket.conversation_id == old.id).first()
    if (prior and prior.status != 'closed') or (not prior and old.status != 'closed'):
        raise HTTPException(status_code=409, detail='El expediente todavía está activo')
    company = db.get(Company, old.company_id) if old.company_id else None
    if not company or not company.is_active:
        raise HTTPException(status_code=409, detail='El expediente no tiene una empresa activa')
    active = db.query(SupportTicket).join(Conversation, Conversation.id == SupportTicket.conversation_id).filter(
        Conversation.wa_user_id == old.wa_user_id, Conversation.company_id == company.id,
        SupportTicket.status != 'closed').first()
    if active:
        raise HTTPException(status_code=409, detail='Ya existe un ticket activo para este contacto y empresa')
    channel = db.query(ConversationChannel).filter(ConversationChannel.conversation_id == old.id).first()
    store_id = prior.store_id if prior and prior.store_id else channel.store_id if channel else None
    store = db.get(Store, store_id) if store_id else None
    if store and store.company_id != company.id:
        store = None
    new = Conversation(company_id=company.id, wa_user_id=old.wa_user_id, state='humano',
                       status='help_pending', updated_at=datetime.utcnow())
    db.add(new)
    db.flush()
    if channel:
        db.add(ConversationChannel(conversation_id=new.id, company_id=company.id,
            store_id=store.id if store else None, phone_number_id=channel.phone_number_id))
    previous_request = db.query(HelpRequest).filter(HelpRequest.conversation_id == old.id).order_by(HelpRequest.id.desc()).first()
    db.add(HelpRequest(company_id=company.id, conversation_id=new.id, wa_user_id=old.wa_user_id,
        body=text, reason='new_request_from_history', status='new',
        is_known_contact=bool(previous_request and previous_request.is_known_contact),
        is_group=bool(previous_request and previous_request.is_group)))
    ticket = ensure_ticket(db, company=company, store=store, conversation=new, description=text)
    db.add(AuditLog(username=user.username, action='new_ticket_from_history', entity='support_ticket',
        entity_id=str(ticket.id), details={'previous_conversation_id':old.id, 'new_conversation_id':new.id,
        'previous_ticket_id':prior.id if prior else None}))
    db.commit()
    return {'conversation_id':new.id, 'ticket_id':ticket.id, 'ticket_code':ticket_code(ticket, company, store)}
