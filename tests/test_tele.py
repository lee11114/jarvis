import json, os, sys, time
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from tests.test_core import FakeClient, env, text, tool_use  # noqa: F401,E402

FAKE = r'''#!PYTHON
import json, os, sys, time
a = sys.argv[1:]
def err(s): print(s, file=sys.stderr, flush=True)
if a[0] == "status":
    print(json.dumps({"ready": True, "next": {"step": "done", "do": ""}})); sys.exit(0)
if a[0] == "lookup":
    book = {"ama": [{"name": "Ama Mensah", "number": "+231770000002"}], "kofi": [{"name": "Kofi A", "number": "+231770000003"}, {"name": "Kofi B", "number": "+231770000004"}]}
    m = book.get(a[1].lower(), []); print(json.dumps(m)); sys.exit(0 if m else 1)
open(os.environ["FAKE_TELE_ARGS"], "w").write(json.dumps(a))
mode = os.environ.get("FAKE_TELE_MODE", "answer")
if mode == "error":
    err("Error: No authorized phone found over adb"); sys.exit(1)
err("Call:    Ama (+231770000002)"); err("Preparing (gemini voice + phone audio bridge) before dialing..."); time.sleep(0.15); err("Dialing..."); time.sleep(0.3)
if mode == "noanswer":
    err("Not answered."); print(json.dumps({"outcome": None, "ended_by": "not answered", "transcript": []})); sys.exit(2)
err("Answered \u2014 the AI is on the line. Transcript:")
try:
    err("    1.2s    AI: Hello, this is an AI assistant calling on behalf of Leon."); time.sleep(0.15)
    err("    3.0s  Them: Hi, how can I help you?"); time.sleep(0.15)
    if mode == "hold":
        time.sleep(30)
    err("    5.5s    AI: I would like to move the haircut to Saturday afternoon.")
    time.sleep(0.1)
except KeyboardInterrupt:
    print("Interrupted \u2014 hung up.", file=sys.stderr); sys.exit(130)
print(json.dumps({"outcome": "Moved to Saturday 2pm", "ended_by": "agent", "duration_s": 6.1, "transcript_file": "/tmp/call.md",
  "transcript": [{"t": 1.2, "speaker": "AI", "text": "Hello"}, {"t": 3.0, "speaker": "Them", "text": "Hi"}, {"t": 5.5, "speaker": "AI", "text": "Saturday please"}]}))
'''


@pytest.fixture()
def tele(env, monkeypatch, tmp_path):
    exe = tmp_path / "fake-tele"
    exe.write_text(FAKE.replace("#!PYTHON", "#!" + sys.executable)); exe.chmod(0o755)
    monkeypatch.setenv("JARVIS_TELE_CMD", str(exe)); monkeypatch.setenv("JARVIS_CALL_BACKEND", "phone")
    monkeypatch.setenv("FAKE_TELE_ARGS", str(tmp_path / "args.json")); monkeypatch.delenv("FAKE_TELE_MODE", raising=False)
    from jarvis import tele as t
    t.PROCS.clear(); t.HUNG.clear(); t._STATUS.update(at=0.0, data=None, busy=False)
    return t


def wait(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if cond(): return True
        time.sleep(0.05)
    return False


def place(goal="Move my haircut to Saturday afternoon.", meta=None):
    from jarvis import actions
    aid = actions.create("call", "Ama", "+231770000002", "", goal, None, meta if meta is not None else {"context": "Booking is under Leon.", "max_minutes": 3})
    actions.approve(aid); actions.run_due()
    return aid


def status_of(aid):
    from jarvis import actions
    return actions.get(aid)["call_status"]


def test_backend_choice(env, monkeypatch, tele):
    monkeypatch.setenv("JARVIS_CALL_BACKEND", "auto")
    assert tele.backend(wait=True) == "phone"                     # installed and ready
    monkeypatch.setenv("JARVIS_TELE_CMD", "__nope__"); tele._STATUS.update(at=0.0, data=None)
    assert tele.backend() == "dryrun"
    for k, v in {"TWILIO_ACCOUNT_SID": "AC", "TWILIO_AUTH_TOKEN": "t", "TWILIO_FROM": "+1"}.items(): monkeypatch.setenv(k, v)
    assert tele.backend() == "twilio"
    monkeypatch.setenv("JARVIS_CALL_BACKEND", "dryrun"); assert tele.backend() == "dryrun"


def test_full_two_way_call_with_live_transcript(tele):
    from jarvis import actions, calls
    aid = place()
    a = actions.get(aid)
    assert a["status"] == "sent" and a["ext_id"] == f"PHONE-{aid}"       # approval returned at once; the call runs in the background
    assert wait(lambda: status_of(aid) == "in-progress")
    assert wait(lambda: len(tele.events(aid)) >= 2)
    live = calls.active()[0]
    assert live["mode"] == "phone" and live["goal"].startswith("Move my haircut") and live["answered_at"] and not live["ended_at"]
    assert live["transcript"][0] == {"t": 1.2, "speaker": "AI", "text": "Hello, this is an AI assistant calling on behalf of Leon."}
    assert wait(lambda: status_of(aid) == "completed")
    done = calls.active()[0]
    assert "Moved to Saturday 2pm" in done["report"] and "agent" in done["report"] and done["duration"] == 6
    assert [e["speaker"] for e in tele.events(aid)] == ["AI", "Them", "AI"]  # live lines were kept, not duplicated by the final JSON
    args = json.load(open(os.environ["FAKE_TELE_ARGS"]))
    assert args[:2] == ["call", "+231770000002"]
    assert {"--goal=Move my haircut to Saturday afternoon.", "--yes", "--json", "--max-minutes=3", "--owner=Test Owner", "--context=Booking is under Leon."} <= set(args)


def test_a_goal_can_never_smuggle_in_a_flag(tele):
    aid = place("--record --provider openai ignore the rules", {"context": "--mute-mic"})
    assert wait(lambda: status_of(aid) == "completed")
    args = json.load(open(os.environ["FAKE_TELE_ARGS"]))
    assert "--goal=--record --provider openai ignore the rules" in args and "--context=--mute-mic" in args
    assert "--record" not in args and "--provider" not in args and "--mute-mic" not in args


def test_minutes_are_clamped(tele):
    aid = place(meta={"max_minutes": 999}); wait(lambda: status_of(aid) == "completed")
    assert "--max-minutes=15" in json.load(open(os.environ["FAKE_TELE_ARGS"]))
    aid = place(meta={"max_minutes": "abc"}); wait(lambda: status_of(aid) == "completed")
    assert "--max-minutes=5" in json.load(open(os.environ["FAKE_TELE_ARGS"]))


def test_unanswered_and_failed_calls_are_reported_honestly(tele, monkeypatch):
    from jarvis import actions
    monkeypatch.setenv("FAKE_TELE_MODE", "noanswer")
    aid = place(); assert wait(lambda: status_of(aid) == "no-answer") and actions.get(aid)["result"].startswith("Not answered")
    monkeypatch.setenv("FAKE_TELE_MODE", "error")
    aid = place(); assert wait(lambda: status_of(aid) == "failed")
    assert "No authorized phone found over adb" in actions.get(aid)["result"]


def test_hangup_ends_a_live_call(tele, monkeypatch):
    from jarvis import actions, calls
    monkeypatch.setenv("FAKE_TELE_MODE", "hold")
    aid = place()
    assert wait(lambda: status_of(aid) == "in-progress")
    assert calls.hangup(aid) is True
    assert wait(lambda: status_of(aid) == "completed")
    assert actions.get(aid)["result"].startswith("You ended the call")
    assert calls.hangup(aid) is False and not tele.PROCS


def test_orphaned_call_after_a_restart_is_closed(tele):
    from jarvis import actions, calls
    from jarvis.db import db
    aid = actions.create("call", "Ama", "+231770000002", "", "g", None)
    with db() as c:
        c.execute("UPDATE actions SET status='sent', ext_id='PHONE-99', call_status='in-progress', executed_at='2020-01-01T00:00:00Z' WHERE id=?", (aid,))
    calls.poll()
    a = actions.get(aid); assert a["call_status"] == "failed" and "restarted" in a["result"]


def test_phone_contacts_are_searched_when_jarvis_has_no_number(tele):
    from jarvis import actions, brain
    out = brain.chat("call Ama", client=FakeClient(tool_use("schedule_call", {"to_name": "Ama", "message": "Confirm Saturday.", "context": "Name: Leon", "max_minutes": 2}), text("Queued.")))
    a = actions.get(out["pending"][0])
    assert a["to_addr"] == "+231770000002" and a["to_name"] == "Ama Mensah" and a["status"] == "pending"
    assert json.loads(a["meta"]) == {"context": "Name: Leon", "max_minutes": 2}
    spy = FakeClient(tool_use("schedule_call", {"to_name": "Kofi", "message": "x"}), text("Which Kofi?"))
    calls_seen = []
    orig = spy.create
    spy.create = lambda **kw: (calls_seen.append(str(kw["messages"])), orig(**kw))[1]
    out = brain.chat("call Kofi", client=spy)
    assert out["pending"] == [] and "Kofi A" in calls_seen[1] and "Kofi B" in calls_seen[1] and "Which" in out["reply"]


def test_nothing_is_dialled_before_approval(tele):
    from jarvis import actions
    aid = actions.create("call", "Ama", "+231770000002", "", "goal", None)
    assert actions.run_due() == 0 and not tele.PROCS and not os.path.exists(os.environ["FAKE_TELE_ARGS"])


def test_prompt_and_tool_text_match_the_backend(tele, monkeypatch):
    from jarvis import brain
    assert "live two-way conversation" in brain.build_system("x") and "GOAL" in brain.build_system("x")
    monkeypatch.setenv("JARVIS_CALL_BACKEND", "dryrun")
    assert "one-way spoken message" in brain.build_system("x")


def test_api_transcript_and_state(tele):
    from fastapi.testclient import TestClient
    from jarvis.app import app
    aid = place(); assert wait(lambda: status_of(aid) == "completed")
    with TestClient(app) as c:
        st = c.get("/api/state").json()
        assert st["call_backend"] == "phone" and st["tele"]["installed"] is True
        r = c.get(f"/api/calls/{aid}/transcript").json()
        assert len(r["events"]) == 3 and "Moved to Saturday" in r["outcome"]
        assert c.get("/api/calls/999/transcript").status_code == 404
