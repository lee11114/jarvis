"""Live call sessions: tracks every call from dialing to hang-up so the dashboard can show it in session."""
from datetime import datetime, timedelta, timezone

from . import channels, tele
from .db import db, log, now_iso

FMT = "%Y-%m-%dT%H:%M:%SZ"
TERMINAL = ("completed", "busy", "failed", "no-answer", "canceled")
_NOT_DONE = "(call_status IS NULL OR call_status NOT IN ('completed','busy','failed','no-answer','canceled'))"


def _ts(s: str) -> datetime:
    return datetime.strptime(s, FMT).replace(tzinfo=timezone.utc)


def script(message: str) -> tuple[list[dict], float]:
    """The spoken lines with approximate start times (seconds after the call connects)."""
    t, out = 1.0, []
    for part, gap in zip(channels.call_parts(message), (1.0, 2.0, 0.3, 0.0)):
        out.append({"text": part, "at": round(t, 1)})
        t += len(part.split()) / 2.5 + gap
    return out, t


def _apply(aid: int, status: str, duration: int | None = None) -> None:
    with db() as c:
        r = c.execute("SELECT call_status, call_started FROM actions WHERE id=?", (aid,)).fetchone()
        if not r or r["call_status"] == status:
            return
        now, sets = now_iso(), {"call_status": status}
        if status == "in-progress" and not r["call_started"]:
            sets["call_started"] = now
        if status in TERMINAL:
            sets["call_ended"] = now
            if duration is None:
                duration = int((_ts(now) - _ts(r["call_started"])).total_seconds()) if r["call_started"] else 0
            sets["duration"] = duration
        c.execute("UPDATE actions SET " + ",".join(f"{k}=?" for k in sets) + " WHERE id=?", (*sets.values(), aid))
        c.execute("INSERT INTO log(ts,event,detail) VALUES (?,?,?)", (now, f"call_{status}", f"#{aid}"))   # same transaction: nothing trails the status


def _simulate(row: dict) -> str:
    age = (datetime.now(timezone.utc) - _ts(row["executed_at"])).total_seconds()
    total = script(row["body"])[1]
    return "ringing" if age < 3 else "in-progress" if age < 3 + total else "completed"


def poll() -> None:
    """Called every couple of seconds by the scheduler."""
    with db() as c:
        rows = [dict(r) for r in c.execute(f"SELECT * FROM actions WHERE kind='call' AND ext_id IS NOT NULL AND {_NOT_DONE}")]
    for r in rows:
        try:
            if r["ext_id"].startswith("PHONE"):       # followed by its own monitor thread; an orphan means Jarvis restarted mid-call
                if r["id"] not in tele.PROCS and (datetime.now(timezone.utc) - _ts(r["executed_at"])).total_seconds() > 30:
                    with db() as c:
                        c.execute("UPDATE actions SET result=? WHERE id=?", ("Jarvis restarted during the call, so its outcome is unknown.", r["id"]))
                    _apply(r["id"], "failed")
                continue
            if r["ext_id"].startswith("DRYRUN"):
                _apply(r["id"], _simulate(r))
            else:
                status, dur = channels.call_status(r["ext_id"])
                _apply(r["id"], status, dur)
        except Exception:  # noqa: BLE001 - a flaky network must never crash the poller
            continue


def hangup(aid: int) -> bool:
    with db() as c:
        r = c.execute(f"SELECT ext_id FROM actions WHERE id=? AND kind='call' AND ext_id IS NOT NULL AND {_NOT_DONE}", (aid,)).fetchone()
    if not r:
        return False
    if r["ext_id"].startswith("PHONE"):
        if not tele.hangup(aid):                   # nothing is running any more: just close the record
            _apply(aid, "completed")
        return True
    if not r["ext_id"].startswith("DRYRUN"):
        channels.hang_up(r["ext_id"])
    _apply(aid, "completed")
    return True


def active() -> list[dict]:
    """Calls in progress, plus any that ended in the last 20 seconds (so the outcome is seen)."""
    now = datetime.now(timezone.utc)
    ended_after, started_after = (now - timedelta(seconds=20)).strftime(FMT), (now - timedelta(hours=2)).strftime(FMT)
    with db() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM actions WHERE kind='call' AND ext_id IS NOT NULL AND executed_at>=? AND (call_ended IS NULL OR call_ended>=?) ORDER BY id DESC LIMIT 5",
            (started_after, ended_after))]
    out = []
    for r in rows:
        if r["call_ended"]:
            elapsed = r["duration"] or 0
        elif r["call_started"]:
            elapsed = (now - _ts(r["call_started"])).total_seconds()
        else:
            elapsed = 0
        phone = r["ext_id"].startswith("PHONE")
        out.append({"id": r["id"], "to_name": r["to_name"], "to_addr": r["to_addr"], "status": r["call_status"] or "queued",
                    "answered_at": r["call_started"], "ended_at": r["call_ended"], "elapsed": round(elapsed, 1),
                    "duration": r["duration"], "dry_run": r["ext_id"].startswith("DRYRUN"), "mode": "phone" if phone else "script",
                    "goal": r["body"] if phone else "", "script": [] if phone else script(r["body"])[0],
                    "transcript": tele.events(r["id"]) if phone else [], "report": (r["result"] or "") if phone and r["call_ended"] else ""})
    return out
