from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from app.routers.super_admin import require_super_admin
from app.routers.phygital_agent import inspect_tree

def test_agent_primary_admin_only():
    assert require_super_admin(SimpleNamespace(username="admin", role="admin", is_active=True))
    for username, role, active in [("other","admin",True),("admin","gerente",True),("admin","admin",False),("operator","operador",True)]:
        with pytest.raises(HTTPException) as exc:
            require_super_admin(SimpleNamespace(username=username,role=role,is_active=active))
        assert exc.value.status_code == 403

def test_tree_valid():
    tree={"nodo_raiz":"inicio","nodos":{"inicio":{"opciones":[{"comando":"1","siguiente":"fin"}]},"fin":{"mensaje":"Fin"}}}
    assert inspect_tree(tree)=={"nodes":2,"tested":1,"failures":0}

def test_missing_root():
    assert inspect_tree({"nodos":{"fin":{}}})["failures"]==1

def test_wrong_destination():
    tree={"nodos":{"inicio":{"opciones":[{"comando":"1","siguiente":"missing"}]}}}
    assert inspect_tree(tree)["failures"]>=1


def test_self_monitor_routes_to_admin(monkeypatch):
    from app.routers.phygital_agent import routing_config
    monkeypatch.setenv("PHYGITAL_MONITOR_PHONE", "5500000000")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE", "525500000000")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE", "5600000000")
    config = routing_config()
    assert config["configured"]
    assert config["self_monitor"]
    assert config["alert_route"] == "admin_dashboard"
    assert config["test_transport"] == "disabled"
    assert "5500000000" not in str(config)

def test_reject_same_test_and_bot(monkeypatch):
    from app.routers.phygital_agent import routing_config
    for key in ("PHYGITAL_MONITOR_PHONE", "PHYGITAL_BOT_PHONE", "PHYGITAL_TEST_PHONE"):
        monkeypatch.setenv(key, "5500000000")
    assert not routing_config()["configured"]


def test_local_diagnosis_needs_no_api(monkeypatch):
    from app.routers import phygital_agent as agent
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(agent, "_history", [{"database":"ok","bridge":"recent_poll","trees":[]}])
    assert agent.diagnose()["mode"] == "local_rules"


def test_agent_locked_until_admin_security_configured(monkeypatch):
    from app.routers.phygital_agent import require_agent_access
    monkeypatch.delenv("PHYGITAL_AGENT_ADMIN_SECURED", raising=False)
    with pytest.raises(HTTPException) as exc:
        require_agent_access(SimpleNamespace(username="admin", role="admin", is_active=True))
    assert exc.value.status_code == 503
