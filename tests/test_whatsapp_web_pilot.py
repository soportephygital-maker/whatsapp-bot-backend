import pytest
from fastapi import HTTPException
from app.routers import whatsapp_web_pilot as p

def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("PHYGITAL_WEB_TEST_ENABLED", raising=False)
    assert not p.status(None)["enabled"]
    with pytest.raises(HTTPException):
        p.start(None)

def test_self_recipient_blocked(monkeypatch):
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000000")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    assert not p._configured()

def test_pilot_requires_connected_worker(monkeypatch):
    monkeypatch.setenv("PHYGITAL_WEB_TEST_ENABLED","1")
    monkeypatch.setenv("PHYGITAL_AGENT_ADMIN_SECURED","1")
    monkeypatch.setenv("PHYGITAL_TEST_PHONE","5550000001")
    monkeypatch.setenv("PHYGITAL_BOT_PHONE","5550000000")
    monkeypatch.setattr(p.whatsapp_central,'available',lambda: True)
    monkeypatch.setattr(p.whatsapp_central,'launch',lambda key: None)
    p.start(None)
    try:
        with pytest.raises(HTTPException) as exc:
            p.send(p.Outbound(text="test"),None)
        assert exc.value.status_code==409
    finally:
        p.stop(None)
