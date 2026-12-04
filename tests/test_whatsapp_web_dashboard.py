from app.routers.whatsapp_web_dashboard import status, router
from app.routers.super_admin import require_super_admin

def test_manual_status_is_truthful():
    result = status(None)
    assert result["automated_transport"] is False
    assert result["connection"] == "not_verified"

def test_status_requires_primary_admin():
    route = next(r for r in router.routes if r.path == "/api/whatsapp-web/status")
    assert any(d.call is require_super_admin for d in route.dependant.dependencies)
