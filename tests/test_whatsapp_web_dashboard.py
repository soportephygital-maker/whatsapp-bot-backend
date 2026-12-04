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
