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
