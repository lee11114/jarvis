import os
import sys
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_OWNER_NAME", "Test Owner")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("JARVIS_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("JARVIS_PASSPHRASE", raising=False)
    monkeypatch.setenv("JARVIS_TELE_CMD", "__no_such_tool__")
    monkeypatch.delenv("JARVIS_CALL_BACKEND", raising=False)
    from jarvis import db
    db.init_db()
    return tmp_path


def tool_use(name, args, id="t1"):
    return NS(stop_reason="tool_use", content=[NS(type="tool_use", id=id, name=name, input=args)])


def text(t):
    return NS(stop_reason="end_turn", content=[NS(type="text", text=t)])


class FakeClient:
    def __init__(self, *responses):
        self.queue = list(responses)
        self.messages = self
        self.system_seen = None

    def create(self, **kw):
        self.system_seen = kw["system"]
        return self.queue.pop(0)


def test_memory_roundtrip_and_dedupe(env):
    from jarvis import memory
    assert memory.remember("Keeps emails short", "style")["duplicate"] is False
    assert memory.remember("keeps emails short", "style")["duplicate"] is True
    assert len(memory.all_facts()) == 1


def test_brain_learns_and_queues_email_without_sending(env):
    from jarvis import actions, brain, memory
    memory.save_contact("Kofi", email="kofi@example.com")
    fake = FakeClient(
        tool_use("remember", {"text": "Signs off with first name only", "category": "style"}),
        tool_use("schedule_email", {"to_name": "Kofi", "subject": "Hi", "body": "Ping.", "send_at": "2099-01-01T09:00:00"}, "t2"),
        text("Queued for approval."),
    )
    out = brain.chat("Email Kofi on Jan 1", client=fake)
    assert out["reply"] == "Queued for approval." and len(out["pending"]) == 1
    a = actions.get(out["pending"][0])
    assert a["status"] == "pending" and a["to_addr"] == "kofi@example.com"
    assert actions.run_due() == 0                      # pending never sends
    brain.chat("hello", client=FakeClient(text("hi")))
    assert "Signs off with first name only" in brain.build_system("x")  # learning persists into the prompt


def test_approval_then_schedule_then_send(env):
    from jarvis import actions
    soon = actions.create("email", "A", "a@x.com", "S", "B", "2099-01-01T09:00:00")
    now = actions.create("email", "B", "b@x.com", "S", "B", None)
    assert actions.approve(soon) and actions.approve(now)
    assert actions.run_due() == 1                      # only the due one
    assert actions.get(now)["status"] == "sent" and "DRY RUN" in actions.get(now)["result"]
    assert actions.get(soon)["status"] == "approved"   # waits for its time
    assert actions.run_due() == 0                      # never sends twice


def test_edit_resets_approval_and_reject(env):
    from jarvis import actions
    aid = actions.create("email", "A", "a@x.com", "S", "B", None)
    actions.approve(aid)
    assert actions.edit(aid, None, "new body", None)
    assert actions.get(aid)["status"] == "pending"
    assert actions.reject(aid) and actions.get(aid)["status"] == "rejected"
    assert not actions.approve(aid)


def test_timezone_conversion(env, monkeypatch):
    from jarvis import actions
    monkeypatch.setenv("JARVIS_TZ", "America/New_York")
    assert actions.parse_when("2026-12-14T09:00:00") == "2026-12-14T14:00:00Z"
    assert actions.parse_when("2026-12-14T09:00:00+00:00") == "2026-12-14T09:00:00Z"


def test_api_flow_and_token_guard(env, monkeypatch):
    from jarvis import actions
    from jarvis.app import app
    monkeypatch.setenv("JARVIS_ACCESS_TOKEN", "s3cret")
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 200
        assert c.get("/api/state").status_code == 401
        h = {"X-Jarvis-Token": "s3cret"}
        assert c.get("/api/state", headers=h).json()["email_live"] is False
        aid = actions.create("email", "A", "a@x.com", "S", "B", None)
        r = c.post(f"/api/actions/{aid}/approve", headers=h)
        assert r.status_code == 200 and r.json()["status"] == "sent"
        assert c.post(f"/api/actions/{aid}/approve", headers=h).status_code == 409
        assert c.get("/").status_code == 200
