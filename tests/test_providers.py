import json as _json
import os, sys
from types import SimpleNamespace as NS
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from tests.test_core import FakeClient, env, text, tool_use  # noqa: F401,E402


def ok(message): return NS(status_code=200, json=lambda: {"choices": [{"message": message}]}, text="")
def err(code, body="x"): return NS(status_code=code, json=lambda: {}, text=body)
MODELS = NS(status_code=200, json=lambda: {"data": [{"id": "whisper-large-v3"}, {"id": "llama-3.1-8b-instant"}, {"id": "llama-3.3-70b-versatile"}]})


@pytest.fixture()
def free(env, monkeypatch):
    from jarvis import engines
    engines.CACHE.clear(); engines.STATE.clear(); engines.LAST["name"] = None
    for k in ("ANTHROPIC_API_KEY", "OPENJARVIS_URL", "OLLAMA_MODEL", "CUSTOM_AI_URL", "CEREBRAS_API_KEY", "OPENROUTER_API_KEY", "JARVIS_BRAIN", "JARVIS_PASSPHRASE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "g"); monkeypatch.setenv("GEMINI_API_KEY", "m")
    return engines


def test_chain_order_free_first_claude_last(free, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "c")
    monkeypatch.setenv("OLLAMA_MODEL", "llama3.1")
    assert free.chain() == ["groq", "gemini", "ollama", "claude"]
    monkeypatch.setenv("JARVIS_BRAIN", "gemini"); assert free.chain() == ["gemini"]
    monkeypatch.setenv("JARVIS_BRAIN", "auto"); monkeypatch.setenv("JARVIS_BRAIN_ORDER", "claude,groq")
    assert free.chain() == ["claude", "groq"]
    st = {b["name"]: b for b in free.status()}
    assert st["groq"]["ready"] and not st["cerebras"]["ready"] and st["claude"]["label"] == "Claude"


def test_model_is_discovered_and_junk_models_skipped(free, monkeypatch):
    from jarvis import brain
    used = []
    monkeypatch.setattr(free.httpx, "get", lambda *a, **k: MODELS)
    monkeypatch.setattr(free.httpx, "post", lambda url, json=None, headers=None, timeout=None: (used.append((url, json["model"], headers)), ok({"content": "hi"}))[1])
    assert brain.chat("hello")["reply"] == "hi"
    assert used[0][0] == "https://api.groq.com/openai/v1/chat/completions"
    assert used[0][1] == "llama-3.3-70b-versatile" and used[0][2] == {"Authorization": "Bearer g"}


def test_openrouter_only_free_models_with_tools(free, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "o"); monkeypatch.setenv("JARVIS_BRAIN", "openrouter")
    listing = {"data": [{"id": "big/paid-model", "supported_parameters": ["tools"]},
                        {"id": "x/no-tools:free", "supported_parameters": ["temperature"]},
                        {"id": "meta/llama-3.3-70b-instruct:free", "supported_parameters": ["tools"]}]}
    monkeypatch.setattr(free.httpx, "get", lambda *a, **k: NS(status_code=200, json=lambda: listing))
    assert free._model(free._spec("openrouter")) == "meta/llama-3.3-70b-instruct:free"


def test_rate_limited_brain_falls_back_to_the_next(free, monkeypatch):
    from jarvis import brain
    monkeypatch.setattr(free.httpx, "get", lambda *a, **k: MODELS)
    calls = []
    def post(url, json=None, headers=None, timeout=None):
        calls.append(url)
        return err(429, "slow down") if "groq" in url else ok({"content": "answered by gemini"})
    monkeypatch.setattr(free.httpx, "post", post)
    out = brain.chat("hello")
    assert out["reply"] == "answered by gemini" and len(calls) == 2
    assert free.LAST["name"] == "gemini" and "rate limit" in free.STATE["groq"]["err"]


def test_no_fallback_after_an_action_so_no_duplicate_drafts(free, monkeypatch):
    from jarvis import brain, memory
    memory.save_contact("Ama", phone="+233201234567")
    monkeypatch.setattr(free.httpx, "get", lambda *a, **k: MODELS)
    call = {"id": "c1", "type": "function", "function": {"name": "schedule_sms", "arguments": _json.dumps({"to_name": "Ama", "body": "Late."})}}
    seq = iter([ok({"content": "", "tool_calls": [call]}), err(429)])
    urls = []
    monkeypatch.setattr(free.httpx, "post", lambda url, json=None, headers=None, timeout=None: (urls.append(url), next(seq))[1])
    with pytest.raises(RuntimeError, match="already acted"):
        brain.chat("text Ama")
    assert len(urls) == 2 and all("groq" in u for u in urls)         # gemini was never asked to redo it
    from jarvis import actions
    assert len(actions.list_actions()) == 1


def test_all_brains_failing_gives_one_clear_message_and_503(free, monkeypatch):
    from fastapi.testclient import TestClient
    from jarvis.app import app
    monkeypatch.setattr(free.httpx, "get", lambda *a, **k: MODELS)
    monkeypatch.setattr(free.httpx, "post", lambda *a, **k: err(401, "bad key"))
    with TestClient(app) as c:
        st = c.get("/api/state").json()
        assert st["ai_ready"] and [b["name"] for b in st["brains"] if b["ready"]] == ["groq", "gemini"]
        r = c.post("/api/chat", json={"message": "hi"})
        assert r.status_code == 503 and "Groq" in r.json()["detail"] and "Gemini" in r.json()["detail"]


def test_no_brain_configured_explains_how_to_add_a_free_one(free, monkeypatch):
    from jarvis import brain
    monkeypatch.delenv("GROQ_API_KEY"); monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        brain.chat("hi")


def test_no_daily_limit_by_default(env, monkeypatch):
    from jarvis import actions
    monkeypatch.delenv("JARVIS_DAILY_LIMIT", raising=False)
    ids = [actions.create("email", "A", f"a{i}@x.com", "S", "B", None) for i in range(40)]
    for i in ids: actions.approve(i)
    actions.run_due()
    assert all(actions.get(i)["status"] == "sent" for i in ids)


def test_ollama_cloud_works_with_just_a_url_and_a_key(free, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY"); monkeypatch.delenv("GEMINI_API_KEY"); monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    assert free.chain() == []
    monkeypatch.setenv("OLLAMA_URL", "https://ollama.com/v1"); monkeypatch.setenv("OLLAMA_API_KEY", "abc.def")
    assert free.chain() == ["ollama"] and free._headers(free._spec("ollama")) == {"Authorization": "Bearer abc.def"}
    monkeypatch.setattr(free.httpx, "get", lambda *a, **k: NS(status_code=200, json=lambda: {"data": [{"id": "gpt-oss:120b"}]}))
    assert free._model(free._spec("ollama")) == "gpt-oss:120b"
    monkeypatch.delenv("OLLAMA_API_KEY"); assert free.chain() == []              # a URL alone is not enough
