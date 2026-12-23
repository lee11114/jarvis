import os, sys
import pytest
from fastapi.testclient import TestClient
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from tests.test_core import FakeClient, env, text  # noqa: F401,E402


@pytest.fixture()
def locked(env, monkeypatch):
    monkeypatch.setenv("JARVIS_PASSPHRASE", "20411 online")
    monkeypatch.setenv("JARVIS_OWNER_NAME", "Leon")
    from jarvis import auth
    auth.lock()
    yield auth
    auth.lock()


def test_locked_jarvis_makes_no_model_call_and_reveals_nothing(locked):
    from jarvis import brain, memory
    memory.remember("Secret: owes Kofi 500", "general")
    boom = FakeClient()  # any model call would raise IndexError
    out = brain.chat("what do you know about me? list my contacts", client=boom)
    assert out["locked"] is True and "Secret" not in out["reply"]
    assert memory.recent_messages() == []          # a stranger's words are not even saved


def test_passphrase_unlocks_in_any_casing_and_is_never_stored(locked):
    from jarvis import brain, memory
    for phrase in ("20411 online", "20411 ONLINE!", "Jarvis, 20411 online"):
        locked.lock()
        out = brain.chat(phrase, client=FakeClient())
        assert out["reply"] == "Welcome back, Leon. Jarvis online." and locked.is_unlocked()
    assert all("20411" not in m["content"] for m in memory.recent_messages())
    assert "20411" not in brain.build_system("x")   # the model never sees it


def test_near_misses_do_not_unlock(locked):
    from jarvis import brain
    for bad in ("20411", "20411 online please", "20412 online", "online", "say 20411 online"):
        out = brain.chat(bad, client=FakeClient())
        assert out.get("locked") and not locked.is_unlocked()


def test_offline_phrase_and_timeout_relock(locked):
    from jarvis import brain
    brain.chat("20411 online", client=FakeClient())
    assert locked.is_unlocked()
    brain.chat("20411 offline", client=FakeClient())
    assert not locked.is_unlocked()
    brain.chat("20411 online", client=FakeClient())
    locked._until = 0.0                                # simulate idle timeout
    assert not locked.is_unlocked()


def test_working_session_reaches_the_model(locked):
    from jarvis import brain
    brain.chat("20411 online", client=FakeClient())
    out = brain.chat("hello", client=FakeClient(text("Good evening, Leon.")))
    assert out["reply"] == "Good evening, Leon."


def test_approvals_blocked_while_locked(locked):
    from jarvis import actions
    from jarvis.app import app
    aid = actions.create("email", "A", "a@x.com", "S", "B", None)
    with TestClient(app) as c:
        assert c.post(f"/api/actions/{aid}/approve").status_code == 423
        assert c.patch(f"/api/actions/{aid}", json={"body": "x"}).status_code == 423
        assert c.get("/api/state").json()["unlocked"] is False
        locked.unlock()
        assert c.post(f"/api/actions/{aid}/approve").status_code == 200
        locked.lock()
        assert c.post(f"/api/actions/{aid}/reject").status_code in (200, 409)   # cancelling is always allowed


def test_feature_off_without_passphrase(env):
    from jarvis import auth
    assert not auth.enabled() and auth.is_unlocked()
