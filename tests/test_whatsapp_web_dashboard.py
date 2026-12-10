from app.routers.whatsapp_web_dashboard import status, router
from app.routers.super_admin import require_super_admin

def test_manual_status_is_truthful():
    result = status(None)
    assert result["automated_transport"] is False
    assert result["connection"] == "not_verified"

def test_status_requires_primary_admin():
    route = next(r for r in router.routes if r.path == "/api/whatsapp-web/status")
    assert any(d.call is require_super_admin for d in route.dependant.dependencies)


def test_whatsapp_uses_dashboard_workspace():
    from app.routers.whatsapp_web_dashboard import JS
    assert "document.getElementById('content')" in JS
    assert "host.replaceChildren(container)" in JS
    assert "position:fixed;inset:5%" not in JS
    assert "document.body.append(container)" not in JS
    assert "observer.observe(host,{childList:true})" in JS
    assert "aria-current','page'" in JS


def test_mobile_support_card_is_creation_only_and_checks_existing_account():
    import inspect
    from app.routers import dashboard_email_milestone_patch
    source = inspect.getsource(dashboard_email_milestone_patch._js)
    section = source.split('async function injectMobileSupportAccount97(){',1)[1].split('async function showChatPhotos99',1)[0]
    assert "root?.querySelector('#createUserBtn')" in section
    assert "rows=await api('/api/auth/usuarios')" in section
    assert "rows.some(u=>String(u.username||'').trim().toLowerCase()==='soporte')" in section
    assert "create.after(box)" in section
    assert "api('/api/auth/crear-usuario'" in section
    assert "/api/auth/soporte/activar" not in section
    assert "MutationObserver" not in section
    assert "DOMContentLoaded" not in section
    assert "root.querySelector('#createUserBtn')!==create" in section


def test_approved_home_uses_real_data_and_existing_inbox():
    from app.routers import dashboard_email_milestone_patch as home, whatsapp_web_dashboard
    js=home._js()
    html=home._html()
    assert 'phygitalHome185' in js
    assert '/api/whatsapp-web/pilot/workspace/overview' in js
    assert 'data-home-count="waiting"' in js
    assert 'data-home-count="tickets"' in js
    assert 'phygital:open-inbox' in js and 'phygital:open-inbox' in whatsapp_web_dashboard.JS
    assert '.home185-columns' in html and '#dashOverview{display:none!important}' in html
    assert 'selectContact(options.recipient)' in whatsapp_web_dashboard.JS


def test_generated_dashboard_javascript_syntax():
    import shutil
    import subprocess
    import pytest
    from app.routers import dashboard_email_milestone_patch, whatsapp_web_dashboard
    node=shutil.which('node')
    if not node:
        pytest.skip('Node.js not installed')
    for script in (dashboard_email_milestone_patch._js(),whatsapp_web_dashboard.JS):
        result=subprocess.run([node,'--check'],input=script,text=True,capture_output=True)
        assert result.returncode==0,result.stderr


def test_permission_matrix_is_admin_only_and_uses_existing_grants():
    from app.routers import dashboard_email_milestone_patch as ui
    js=ui._js()
    assert 'navPermissions189' in js
    assert 'if(!psIsSuperAdmin())' in js
    assert '/api/whatsapp-web/pilot/workspace/users/' in js
    assert 'perm189WhatsApp' in js and 'perm189Details' in js
    assert 'home189InboxAccess' in js


def test_case_chat_reuses_original_actions_and_scoped_history():
    from app.routers import dashboard_email_milestone_patch as ui, whatsapp_web_dashboard
    js=ui._js()
    assert 'case191Workspace' in js and 'await _case191OpenChat(id)' in js
    assert 'composer.append(input,send)' in js
    assert 'tools.append(node)' in js
    assert "api('/api/conversaciones/'+id+'/mensajes')" in js
    assert 'case191Current(id,box)' in js
    assert '.case191-layout' in ui._html()
    assert 'header,summary,tabs,layout,settings' in whatsapp_web_dashboard.JS
    assert 'flex-wrap:wrap;overflow:visible!important' in whatsapp_web_dashboard.JS


def test_company_history_and_inline_photo_paths():
    from app.routers import dashboard_email_milestone_patch as ui
    js=ui._js()
    assert 'history192Cards' in js and '/api/conversation-history/companies' in js
    assert 'history192OpenCompany' in js
    assert "'/api/conversaciones/'+id+'/fotografias'" in js
    assert 'Number(p.message_id)===Number(m.id)' in js
    assert 'Imagen no disponible en este mensaje' in js
    assert '.history192-grid' in ui._html()
