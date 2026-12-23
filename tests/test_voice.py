import os, sys, time
from types import SimpleNamespace as NS
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from tests.test_core import FakeClient, env, text, tool_use  # noqa: F401,E402

AUDIO = b"x" * 4000


@pytest.fixture()
def sp(env, monkeypatch):
    from jarvis import speech
    speech._MODEL.clear()
    for k in ("GROQ_API_KEY", "JARVIS_STT_URL", "JARVIS_STT_KEY", "JARVIS_STT_MODEL", "JARVIS_PASSPHRASE"): monkeypatch.delenv(k, raising=False)
    return speech


def groq(monkeypatch, sp, status=200, text_="hello jarvis"):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_testkey1234567890")
    sent = {}
    monkeypatch.setattr(sp.httpx, "get", lambda url, headers=None, timeout=None: NS(json=lambda: {"data": [{"id": "llama-3.3-70b"}, {"id": "whisper-large-v3"}, {"id": "whisper-large-v3-turbo"}]}))
    def post(url, headers=None, data=None, files=None, timeout=None):
        sent.update(url=url, headers=headers, data=data, files=files)
        return NS(status_code=status, json=lambda: {"text": f"  {text_} "})
    monkeypatch.setattr(sp.httpx, "post", post)
    return sent


def test_transcribes_with_the_best_whisper_model(sp, monkeypatch):
    sent = groq(monkeypatch, sp)
    assert sp.ready() and sp.transcribe(AUDIO, "audio/webm;codecs=opus", "en-GB") == "hello jarvis"
    assert sent["url"] == "https://api.groq.com/openai/v1/audio/transcriptions" and sent["data"]["model"] == "whisper-large-v3-turbo" and sent["data"]["language"] == "en"
    assert sent["files"]["file"][0] == "speech.webm" and sent["headers"] == {"Authorization": "Bearer gsk_testkey1234567890"}


def test_file_type_follows_the_recording(sp, monkeypatch):
    sent = groq(monkeypatch, sp)
    for mime, ext in (("audio/ogg;codecs=opus", "ogg"), ("audio/mp4", "mp4"), ("audio/wav", "wav"), ("audio/mpeg", "mp3")):
        sp.transcribe(AUDIO, mime); assert sent["files"]["file"][0] == f"speech.{ext}"


def test_clear_errors_for_every_failure(sp, monkeypatch):
    assert not sp.ready()
    with pytest.raises(sp.SpeechError, match="GROQ_API_KEY"): sp.transcribe(AUDIO)
    groq(monkeypatch, sp)
    with pytest.raises(sp.SpeechError, match="too short"): sp.transcribe(b"x")
    with pytest.raises(sp.SpeechError, match="too long"): sp.transcribe(b"x" * 13_000_000)
    groq(monkeypatch, sp, status=401)
    with pytest.raises(sp.SpeechError, match="rejected the key"): sp.transcribe(AUDIO)
    groq(monkeypatch, sp, status=429)
    with pytest.raises(sp.SpeechError, match="rate limit"): sp.transcribe(AUDIO)
    monkeypatch.setattr(sp.httpx, "post", lambda *a, **k: (_ for _ in ()).throw(sp.httpx.ConnectError("x")))
    with pytest.raises(sp.SpeechError, match="Could not reach"): sp.transcribe(AUDIO)


def test_transcribe_endpoint_works_while_locked_so_voice_unlock_is_possible(sp, monkeypatch):
    from fastapi.testclient import TestClient
    from jarvis import auth
    from jarvis.app import app
    groq(monkeypatch, sp, text_="twenty four eleven online")
    monkeypatch.setenv("JARVIS_PASSPHRASE", "20411 online"); auth.lock()
    with TestClient(app) as c:
        r = c.post("/api/transcribe?lang=en-US", content=AUDIO, headers={"content-type": "audio/webm"})
        assert r.status_code == 200 and r.json()["text"] == "twenty four eleven online" and c.get("/api/state").json()["stt_ready"] is True
        assert c.post("/api/transcribe", content=b"x", headers={"content-type": "audio/webm"}).status_code == 422
        monkeypatch.delenv("GROQ_API_KEY")
        r = c.post("/api/transcribe", content=AUDIO, headers={"content-type": "audio/webm"})
        assert r.status_code == 503 and "GROQ_API_KEY" in r.json()["detail"]


# ------------------------------------------------------------- settings ----
@pytest.fixture()
def settings_env(env, monkeypatch, tmp_path):
    from jarvis import auth
    f = tmp_path / ".env"
    f.write_text("# my notes\nGROQ_API_KEY=             # free key\nJARVIS_OWNER_NAME=Leon\nOTHER=keep\n")
    monkeypatch.setenv("JARVIS_ENV_FILE", str(f)); monkeypatch.setenv("JARVIS_PASSPHRASE", "20411 online")
    for k in ("GROQ_API_KEY", "GEMINI_API_KEY"): monkeypatch.setenv(k, "")
    auth.lock()
    yield f
    auth.lock()


def test_keys_are_saved_to_env_applied_instantly_and_never_echoed(settings_env, monkeypatch):
    from fastapi.testclient import TestClient
    from jarvis import auth, engines
    from jarvis.app import app
    secret = "gsk_ABCDEFGHIJKLMNOP1234"
    with TestClient(app) as c:
        # Saving keys works even while locked: Settings opens itself on a brand-new install, before anyone
        # has said the passphrase, so gating it on unlock would make first-run setup impossible.
        assert auth.is_unlocked() is False
        r = c.post("/api/settings", json={"values": {"GROQ_API_KEY": secret, "GEMINI_API_KEY": "AIzaSyTESTKEY123456"}})
        assert r.status_code == 200
        body = r.text
        assert secret not in body and r.json()["keys"]["GROQ_API_KEY"] == {"label": "Groq", "link": "https://console.groq.com/keys", "set": True, "hint": "\u20261234"}
        txt = settings_env.read_text()
        assert "GROQ_API_KEY=" + secret in txt and "# my notes" in txt and "OTHER=keep" in txt and "# free key" not in txt and txt.count("GROQ_API_KEY") == 1
        assert os.environ["GROQ_API_KEY"] == secret and engines.chain()[:2] == ["groq", "gemini"]          # no restart needed
        assert c.get("/api/settings").json()["keys"]["GEMINI_API_KEY"]["set"] is True and secret not in c.get("/api/settings").text
        r = c.post("/api/settings", json={"values": {"GEMINI_API_KEY": ""}}).json()                         # blank removes it
        assert r["keys"]["GEMINI_API_KEY"]["set"] is False and "GEMINI_API_KEY" not in settings_env.read_text()


def test_only_known_keys_and_clean_values_are_accepted(settings_env):
    from fastapi.testclient import TestClient
    from jarvis import auth
    from jarvis.app import app
    auth.unlock()
    with TestClient(app) as c:
        assert c.post("/api/settings", json={"values": {"PATH": "/evil"}}).status_code == 400
        assert c.post("/api/settings", json={"values": {"JARVIS_PASSPHRASE": "x"}}).status_code == 400
        assert c.post("/api/settings", json={"values": {"GROQ_API_KEY": "abc\nEVIL=1"}}).status_code == 400
        assert c.post("/api/settings", json={"values": {"GROQ_API_KEY": "has space"}}).status_code == 400
    assert "EVIL" not in settings_env.read_text()


def test_brain_test_button_reports_speed_or_the_reason(settings_env, monkeypatch):
    from fastapi.testclient import TestClient
    from jarvis import auth, engines
    from jarvis.app import app
    monkeypatch.setenv("GROQ_API_KEY", "gsk_x1234567890123"); engines.CACHE.clear()
    monkeypatch.setattr(engines.httpx, "get", lambda *a, **k: NS(status_code=200, json=lambda: {"data": [{"id": "llama-3.3-70b-versatile"}]}))
    state = {"code": 200}
    monkeypatch.setattr(engines.httpx, "post", lambda *a, **k: NS(status_code=state["code"], text="nope", json=lambda: {"choices": [{"message": {"content": "OK"}}]}))
    with TestClient(app) as c:
        assert auth.is_unlocked() is False
        r = c.post("/api/brains/test", json={"name": "groq"}).json()   # testing a brain works while locked too
        assert r["ok"] and r["reply"] == "OK" and r["model"] == "llama-3.3-70b-versatile" and r["ms"] >= 0
        state["code"] = 401
        r = c.post("/api/brains/test", json={"name": "groq"}).json()
        assert not r["ok"] and "rejected the key" in r["error"]
        assert "not set up" in c.post("/api/brains/test", json={"name": "cerebras"}).json()["error"]
        assert "Unknown" in c.post("/api/brains/test", json={"name": "nope"}).json()["error"]


# --------------------------------------------------- live chat time budget ----
def test_compat_brain_stops_researching_when_time_is_nearly_up(env, monkeypatch):
    from jarvis import engines
    monkeypatch.setenv("GROQ_API_KEY", "g"); monkeypatch.setenv("GROQ_MODEL", "m"); monkeypatch.setenv("JARVIS_BRAIN", "groq")
    clock = [0.0]
    monkeypatch.setattr(engines, "time", NS(monotonic=lambda: clock[0], time=time.time))
    seen = []
    call = {"id": "c1", "type": "function", "function": {"name": "remember", "arguments": '{"text":"x"}'}}
    def post(url, headers=None, timeout=None, json=None):
        seen.append(json)
        clock[0] += 19                                           # each round is slow
        msg = {"content": "", "tool_calls": [call]} if "tools" in json and len(seen) == 1 else {"content": "Here is what I have."}
        return NS(status_code=200, json=lambda: {"choices": [{"message": msg}]}, text="")
    monkeypatch.setattr(engines.httpx, "post", post)
    out = engines.chat_compat("groq", "sys", [{"role": "user", "content": "hi"}], [{"name": "remember", "description": "d", "input_schema": {"type": "object"}}], lambda *a: "ok", [], deadline=25.0)
    assert out == "Here is what I have." and "tools" in seen[0] and seen[0]["max_tokens"] == 450
    assert "tools" not in seen[1] and seen[1]["messages"][-1]["content"].startswith("Time is nearly up") and seen[1]["max_tokens"] == 450


def test_voice_turns_are_short_budgeted_and_reported(env, monkeypatch):
    from jarvis import brain
    monkeypatch.delenv("JARVIS_PASSPHRASE", raising=False)
    kws = []
    class Spy(FakeClient):
        def create(self, **kw): kws.append(kw); return super().create(**kw)
    out = brain.chat("what is on my plate", client=Spy(text("Two drafts are waiting.")), voice=True)
    assert out["reply"] == "Two drafts are waiting." and out["elapsed"] >= 0 and "brain" in out
    assert "LIVE VOICE CHAT" in kws[0]["system"] and kws[0]["max_tokens"] == 450 and "tools" in kws[0]
    brain.chat("typed question", client=Spy(text("ok")), voice=False)
    assert "LIVE VOICE CHAT" not in kws[1]["system"] and kws[1]["max_tokens"] == 1500


def test_claude_is_also_forced_to_answer_when_time_runs_out(env, monkeypatch):
    from jarvis import brain
    monkeypatch.delenv("JARVIS_PASSPHRASE", raising=False)
    clock = [0.0]
    monkeypatch.setattr(brain, "time", NS(monotonic=lambda: clock[0]))
    kws = []
    class Spy(FakeClient):
        def create(self, **kw):
            kws.append({"tools": "tools" in kw, "last": kw["messages"][-1]}); r = super().create(**kw); clock[0] += 20; return r
    out = brain.chat("research it", client=Spy(tool_use("remember", {"text": "a fact"}), text("Short answer.")), voice=True)
    assert out["reply"] == "Short answer." and kws[0]["tools"] and not kws[1]["tools"]
    assert any(b.get("text", "").startswith("Time is nearly up") for b in kws[1]["last"]["content"])


def test_research_tools_decline_when_the_voice_budget_is_gone(env, monkeypatch):
    from jarvis import brain
    clock = [0.0]
    monkeypatch.setattr(brain, "time", NS(monotonic=lambda: clock[0]))
    brain._new_turn("x", voice=True); clock[0] = settings_seconds = 24.0
    assert "Out of time" in brain.run_tool("web_search", {"query": "x"}, []) and "Out of time" in brain.run_tool("search_place", {"query": "x"}, [])
    assert "Out of time" not in brain.run_tool("remember", {"text": "still works"}, [])


def test_ollama_cloud_key_and_url_have_a_working_test_button(settings_env, monkeypatch):
    """Regression test: OLLAMA_URL and OLLAMA_API_KEY were missing from the dashboard's brain-name map,
    so their rows had no way to run Settings > Test and silently looked broken."""
    import re
    from jarvis.app import app
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        c.post("/api/settings", json={"values": {"OLLAMA_URL": "https://ollama.com/v1", "OLLAMA_API_KEY": "abc.def123"}})
    js = open("jarvis/static/index.html").read()
    m = re.search(r"const BRAIN_OF = \{([^}]*)\};", js)
    assert m and "OLLAMA_URL: 'ollama'" in m.group(1) and "OLLAMA_API_KEY: 'ollama'" in m.group(1)


def test_first_run_setup_never_requires_unlocking_first(settings_env, monkeypatch):
    """The exact bug reported: Settings opens itself automatically before anyone has said the passphrase,
    so saving or testing a key must work while locked, start to finish."""
    from fastapi.testclient import TestClient
    from jarvis import auth, engines
    from jarvis.app import app
    monkeypatch.setattr(engines.httpx, "get", lambda *a, **k: NS(status_code=200, json=lambda: {"data": [{"id": "llama-3.3-70b-versatile"}]}))
    monkeypatch.setattr(engines.httpx, "post", lambda *a, **k: NS(status_code=200, text="", json=lambda: {"choices": [{"message": {"content": "OK"}}]}))
    # A brand-new install has no brain configured yet; blank every key regardless of what this
    # sandbox's own environment happens to carry, so the test reflects a real first run.
    for k in ("ANTHROPIC_API_KEY", "CEREBRAS_API_KEY", "OPENROUTER_API_KEY", "OLLAMA_MODEL", "OLLAMA_URL", "OLLAMA_API_KEY", "CUSTOM_AI_URL", "OPENJARVIS_URL"):
        monkeypatch.setenv(k, "")
    with TestClient(app) as c:
        assert auth.is_unlocked() is False
        st = c.get("/api/state").json()
        assert st["lock_enabled"] and not st["unlocked"] and not st["ai_ready"]          # the exact state of a fresh install
        r = c.post("/api/settings", json={"values": {"GROQ_API_KEY": "gsk_newuserkey1234567890"}})
        assert r.status_code == 200 and r.json()["keys"]["GROQ_API_KEY"]["set"] is True
        t = c.post("/api/brains/test", json={"name": "groq"}).json()
        assert t["ok"] is True and t["reply"] == "OK"
        assert c.get("/api/state").json()["ai_ready"] is True
        assert auth.is_unlocked() is False                                               # still locked: nothing here unlocked it
