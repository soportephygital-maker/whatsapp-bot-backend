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
