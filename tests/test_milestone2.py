import os
import sys
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from tests.test_core import FakeClient, env, text, tool_use  # noqa: F401,E402


def test_normalize_phone():
    from jarvis.channels import normalize_phone
    assert normalize_phone("+231 77-123-4567") == "+231771234567"
    assert normalize_phone("00233201234567") == "+233201234567"
    with pytest.raises(ValueError):
        normalize_phone("0771234567")


def test_brain_queues_sms_and_call_for_approval(env):
    from jarvis import actions, brain, memory
    memory.save_contact("Ama", phone="+233201234567")
    fake = FakeClient(
        tool_use("schedule_sms", {"to_name": "Ama", "body": "Running late."}),
        tool_use("schedule_call", {"to_name": "Ama", "message": "Your appointment is at 2pm.", "send_at": "2099-01-01T08:00:00"}, "t2"),
        tool_use("schedule_sms", {"to_phone": "0771234567", "body": "x"}, "t3"),
        text("Queued."),
    )
    out = brain.chat("text and call Ama", client=fake)
    assert len(out["pending"]) == 2
    kinds = {actions.get(i)["kind"] for i in out["pending"]}
    assert kinds == {"sms", "call"}
    assert all(actions.get(i)["status"] == "pending" for i in out["pending"])
    assert actions.run_due() == 0


def test_sms_and_call_dry_run_after_approval(env):
    from jarvis import actions
    s = actions.create("sms", "Ama", "+233201234567", "", "Hi", None)
    c = actions.create("call", "Ama", "+233201234567", "", "Hello", None)
    actions.approve(s), actions.approve(c)
    assert actions.run_due() == 2
    assert "DRY RUN" in actions.get(s)["result"] and "DRY RUN" in actions.get(c)["result"]


def test_twilio_requests_are_well_formed(env, monkeypatch):
    from jarvis import actions, channels
    for k, v in {"TWILIO_ACCOUNT_SID": "ACtest", "TWILIO_AUTH_TOKEN": "tok", "TWILIO_FROM": "+15550001111"}.items():
        monkeypatch.setenv(k, v)
    sent = []

    def fake_post(url, data=None, auth=None, timeout=None):
        sent.append((url, data, auth))
        return NS(status_code=201, json=lambda: {"sid": "SM123"}, text="")

    monkeypatch.setattr(channels.httpx, "post", fake_post)
    s = actions.create("sms", "Ama", "+233201234567", "", "Hi there", None)
    c = actions.create("call", "Ama", "+233201234567", "", "Meet at 2 & bring <ID>", None)
    actions.approve(s), actions.approve(c)
    actions.run_due()
    (u1, d1, a1), (u2, d2, _) = sent
    assert u1.endswith("/Accounts/ACtest/Messages.json") and a1 == ("ACtest", "tok")
    assert d1["To"] == "+233201234567" and "Jarvis" in d1["Body"]
    assert u2.endswith("/Calls.json")
    assert "an automated A I assistant" in d2["Twiml"] and "&amp;" in d2["Twiml"] and "&lt;ID&gt;" in d2["Twiml"]
    assert actions.get(s)["status"] == "sent" and "SM123" in actions.get(s)["result"]


def test_twilio_failure_is_reported_not_hidden(env, monkeypatch):
    from jarvis import actions, channels
    for k, v in {"TWILIO_ACCOUNT_SID": "AC", "TWILIO_AUTH_TOKEN": "t", "TWILIO_FROM": "+1555"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(channels.httpx, "post", lambda *a, **k: NS(status_code=400, json=lambda: {"message": "Invalid To"}, text=""))
    a = actions.create("sms", "X", "+233201234567", "", "Hi", None)
    actions.approve(a); actions.run_due()
    assert actions.get(a)["status"] == "failed" and "Invalid To" in actions.get(a)["result"]


def test_daily_limit_blocks_runaway(env, monkeypatch):
    from jarvis import actions
    monkeypatch.setenv("JARVIS_DAILY_LIMIT", "1")
    ids = [actions.create("email", "A", f"a{i}@x.com", "S", "B", None) for i in range(3)]
    for i in ids:
        actions.approve(i)
    actions.run_due()
    statuses = sorted(actions.get(i)["status"] for i in ids)
    assert statuses == ["failed", "failed", "sent"]
