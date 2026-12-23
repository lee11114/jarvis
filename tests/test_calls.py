import os, sys
from types import SimpleNamespace as NS
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from tests.test_core import env  # noqa: F401,E402


def placed_call(msg="Your appointment is at 2pm."):
    from jarvis import actions
    aid = actions.create("call", "Ama", "+233201234567", "", msg, None)
    actions.approve(aid); actions.run_due()
    return aid


def age_call(aid, seconds):
    from datetime import datetime, timedelta, timezone
    from jarvis.db import db
    t = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db() as c:
        c.execute("UPDATE actions SET executed_at=? WHERE id=?", (t, aid))


def test_dry_run_call_plays_out_in_session(env):
    from jarvis import actions, calls
    aid = placed_call()
    a = actions.get(aid)
    assert a["status"] == "sent" and a["ext_id"] == f"DRYRUN-{aid}" and a["call_status"] == "queued"
    v = calls.active()[0]
    assert v["to_name"] == "Ama" and v["dry_run"] and len(v["script"]) == 4
    assert "automated A I assistant" in v["script"][0]["text"] and v["script"][2]["text"].startswith("I will repeat that.")
    assert [l["at"] for l in v["script"]] == sorted(l["at"] for l in v["script"])
    age_call(aid, 1);  calls.poll(); assert actions.get(aid)["call_status"] == "ringing"
    age_call(aid, 8);  calls.poll()
    a = actions.get(aid); assert a["call_status"] == "in-progress" and a["call_started"]
    assert calls.active()[0]["answered_at"] and calls.active()[0]["ended_at"] is None
    age_call(aid, 600); calls.poll()
    a = actions.get(aid); assert a["call_status"] == "completed" and a["call_ended"] is not None
    assert calls.active()[0]["ended_at"]              # outcome stays visible briefly


def test_ended_calls_disappear_and_hangup_works(env):
    from jarvis import actions, calls
    aid = placed_call()
    age_call(aid, 8); calls.poll()
    assert calls.hangup(aid) is True and actions.get(aid)["call_status"] == "completed"
    assert calls.hangup(aid) is False                  # nothing left to hang up
    from jarvis.db import db
    with db() as c:
        c.execute("UPDATE actions SET call_ended='2020-01-01T00:00:00Z' WHERE id=?", (aid,))
    assert calls.active() == []


def test_hangup_while_ringing_records_zero_duration(env):
    from jarvis import actions, calls
    aid = placed_call()
    age_call(aid, 1); calls.poll()
    calls.hangup(aid)
    a = actions.get(aid); assert a["call_status"] == "completed" and a["duration"] == 0 and a["call_started"] is None


def test_real_twilio_status_polling_and_hangup(env, monkeypatch):
    from jarvis import actions, calls, channels
    for k, v in {"TWILIO_ACCOUNT_SID": "ACt", "TWILIO_AUTH_TOKEN": "t", "TWILIO_FROM": "+1555"}.items():
        monkeypatch.setenv(k, v)
    posts, states = [], iter([{"status": "ringing"}, {"status": "in-progress"}, {"status": "completed", "duration": "34"}])
    monkeypatch.setattr(channels.httpx, "post", lambda url, data=None, auth=None, timeout=None: (posts.append((url, data)), NS(status_code=201, json=lambda: {"sid": "CA1"}, text=""))[1])
    monkeypatch.setattr(channels.httpx, "get", lambda url, auth=None, timeout=None: NS(status_code=200, json=lambda: next(states)))
    aid = placed_call()
    assert actions.get(aid)["ext_id"] == "CA1" and not calls.active()[0]["dry_run"]
    for expect in ("ringing", "in-progress", "completed"):
        calls.poll(); assert actions.get(aid)["call_status"] == expect
    assert actions.get(aid)["duration"] == 34
    aid2 = placed_call("Second call.")                 # hang up a live real call
    assert calls.hangup(aid2) is True
    assert posts[-1][0].endswith("/Calls/CA1.json") and posts[-1][1] == {"Status": "completed"}


def test_poller_survives_network_errors(env, monkeypatch):
    from jarvis import actions, calls, channels
    for k, v in {"TWILIO_ACCOUNT_SID": "ACt", "TWILIO_AUTH_TOKEN": "t", "TWILIO_FROM": "+1555"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(channels.httpx, "post", lambda *a, **k: NS(status_code=201, json=lambda: {"sid": "CA9"}, text=""))
    aid = placed_call()
    def boom(*a, **k): raise channels.httpx.ConnectError("down")
    monkeypatch.setattr(channels.httpx, "get", boom)
    calls.poll()
    assert actions.get(aid)["call_status"] == "queued"


def test_api_endpoints_and_hangup_works_while_locked(env, monkeypatch):
    from fastapi.testclient import TestClient
    from jarvis import auth
    from jarvis.app import app
    monkeypatch.setenv("JARVIS_PASSPHRASE", "20411 online"); auth.lock()
    aid = placed_call()
    with TestClient(app) as c:
        r = c.get("/api/calls/active").json()
        assert r["calls"][0]["id"] == aid
        assert c.post(f"/api/actions/{aid}/hangup").status_code == 200        # safety control: no unlock needed
        assert c.post(f"/api/actions/{aid}/hangup").status_code == 409
    auth.lock()


def test_old_database_is_migrated(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    con = sqlite3.connect(tmp_path / "jarvis.db")
    con.execute("CREATE TABLE actions (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, to_name TEXT, to_addr TEXT NOT NULL, subject TEXT, body TEXT NOT NULL, send_at TEXT, status TEXT NOT NULL, result TEXT, created_at TEXT NOT NULL, decided_at TEXT, executed_at TEXT)")
    con.commit(); con.close()
    from jarvis import db
    db.init_db()
    with db.db() as c:
        cols = {r["name"] for r in c.execute("PRAGMA table_info(actions)")}
    assert {"ext_id", "call_status", "call_started", "call_ended", "duration"} <= cols
