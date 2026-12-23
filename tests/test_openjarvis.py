import json as _json
import os, sys
from types import SimpleNamespace as NS
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from tests.test_core import env  # noqa: F401,E402


def reply(message, status=200):
    return NS(status_code=status, json=lambda: {"choices": [{"message": message, "finish_reason": "stop"}]}, text="err")


@pytest.fixture()
def local(env, monkeypatch):
    monkeypatch.setenv("JARVIS_BRAIN", "openjarvis")
    monkeypatch.setenv("OPENJARVIS_URL", "http://x:8222")
    monkeypatch.setenv("OPENJARVIS_MODEL", "m")
    monkeypatch.delenv("JARVIS_PASSPHRASE", raising=False)
    from jarvis import engines
    engines.CACHE.clear()
    return engines


def test_brain_selection(env, monkeypatch):
    from jarvis import engines
    monkeypatch.setenv("JARVIS_BRAIN", "auto")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENJARVIS_URL", raising=False)
    assert engines.pick() == "claude" and not engines.ready()
    monkeypatch.setenv("OPENJARVIS_URL", "http://127.0.0.1:8222")
    assert engines.pick() == "openjarvis" and engines.ready()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert engines.pick() == "openjarvis"            # free/local brains come before Claude
    monkeypatch.delenv("OPENJARVIS_URL")
    assert engines.pick() == "claude"
    monkeypatch.setenv("OPENJARVIS_URL", "http://127.0.0.1:8222")
    monkeypatch.setenv("JARVIS_BRAIN", "openjarvis")
    assert engines.pick() == "openjarvis"


def test_local_brain_drafts_through_the_approval_gate(local, monkeypatch):
    from jarvis import actions, brain, memory
    memory.save_contact("Ama", phone="+233201234567")
    call = {"id": "c1", "type": "function", "function": {"name": "schedule_sms", "arguments": _json.dumps({"to_name": "Ama", "body": "Running late."})}}
    queue = [reply({"content": "", "tool_calls": [call]}), reply({"content": "Queued for your approval."})]
    seen = []
    def fake_post(url, json=None, headers=None, timeout=None):
        seen.append((url, json)); return queue.pop(0)
    monkeypatch.setattr(local.httpx, "post", fake_post)
    out = brain.chat("text Ama I am late")
    assert out["reply"] == "Queued for your approval." and len(out["pending"]) == 1
    assert actions.get(out["pending"][0])["status"] == "pending"      # drafted, never sent
    assert actions.run_due() == 0
    assert seen[0][0] == "http://x:8222/v1/chat/completions"
    names = {t["function"]["name"] for t in seen[0][1]["tools"]}
    assert {"remember", "schedule_email", "schedule_sms", "schedule_call"} <= names
    assert seen[0][1]["messages"][0]["role"] == "system" and "one and only master" in seen[0][1]["messages"][0]["content"]
    assert seen[1][1]["messages"][-1]["role"] == "tool"               # tool result went back to the model


def test_model_is_discovered_and_bad_arguments_survive(local, monkeypatch):
    from jarvis import brain
    monkeypatch.delenv("OPENJARVIS_MODEL")
    monkeypatch.setattr(local.httpx, "get", lambda *a, **k: NS(json=lambda: {"data": [{"id": "qwen3"}]}))
    bad = {"id": "c1", "type": "function", "function": {"name": "remember", "arguments": "{not json"}}
    queue = [reply({"content": "", "tool_calls": [bad]}), reply({"content": "ok"})]
    used = []
    def fake_post(url, json=None, headers=None, timeout=None):
        used.append(json["model"]); return queue.pop(0)
    monkeypatch.setattr(local.httpx, "post", fake_post)
    assert brain.chat("hello")["reply"] == "ok" and used[0] == "qwen3"


def test_clear_errors_when_openjarvis_is_down_or_unset(local, monkeypatch):
    from jarvis import brain
    def boom(*a, **k): raise local.httpx.ConnectError("refused")
    monkeypatch.setattr(local.httpx, "post", boom)
    with pytest.raises(RuntimeError, match="jarvis serve"):
        brain.chat("hi")
    monkeypatch.setenv("OPENJARVIS_URL", "")
    with pytest.raises(RuntimeError, match="OPENJARVIS_URL"):
        brain.chat("hi")


def test_api_reports_engine_and_maps_failure_to_503(local, monkeypatch):
    from fastapi.testclient import TestClient
    from jarvis.app import app
    monkeypatch.setattr(local.httpx, "post", lambda *a, **k: (_ for _ in ()).throw(local.httpx.ConnectError("x")))
    with TestClient(app) as c:
        st = c.get("/api/state").json()
        assert st["engine"] == "openjarvis" and st["ai_ready"] is True
        r = c.post("/api/chat", json={"message": "hi"})
        assert r.status_code == 503 and "OpenJarvis" in r.json()["detail"]
