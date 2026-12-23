"""Two-way phone calls from the master's own Android phone, through claude-tele-connect (MIT licence,
https://github.com/CyberTron957/claude-tele-connect). Jarvis runs its CLI in the background, follows the live
transcript, and can hang up. Every call still needs the master's approval first.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from collections import deque

from .config import _env, settings
from .db import db, log

PROCS: dict[int, subprocess.Popen] = {}
HUNG: set[int] = set()
_STATUS = {"at": 0.0, "data": None, "busy": False}
RE_TX = re.compile(r"^\s*(\d+(?:\.\d+)?)s\s+(AI|Them):\s?(.*)$")


def exe() -> str | None:
    c = _env("JARVIS_TELE_CMD") or "claude-tele-connect"
    return shutil.which(c) or (c if os.path.isfile(c) else None)


def installed() -> bool:
    return exe() is not None


def _refresh() -> None:
    _STATUS["busy"] = True
    try:
        r = subprocess.run([exe(), "status", "--json"], capture_output=True, text=True, timeout=45)
        data = json.loads(r.stdout or "{}")
    except Exception:  # noqa: BLE001
        data = {"ready": False, "next": {"do": "Could not check the phone setup: run `claude-tele-connect status`."}}
    _STATUS.update(at=time.time(), data=data, busy=False)


def status(wait: bool = False) -> dict | None:
    """Cached 'is the phone ready' answer. Never blocks unless wait=True and nothing is known yet."""
    if installed() and time.time() - _STATUS["at"] > 60 and not _STATUS["busy"]:
        if wait and _STATUS["data"] is None:
            _refresh()
        else:
            threading.Thread(target=_refresh, daemon=True).start()
    return _STATUS["data"]


def backend(wait: bool = False) -> str:
    b = _env("JARVIS_CALL_BACKEND", "auto").lower()
    if b in ("phone", "twilio", "dryrun"):
        return b
    s = status(wait) if installed() else None
    if s and s.get("ready"):
        return "phone"
    return "twilio" if settings.twilio_configured else "dryrun"


def in_use() -> bool:
    return backend() == "phone"


def summary() -> dict:
    s = status() if installed() else None
    return {"installed": installed(), "ready": None if s is None else bool(s.get("ready")),
            "next": "" if not s or s.get("ready") else str((s.get("next") or {}).get("do", ""))[:200]}


def call_prompt() -> str:
    o = settings.owner_name
    if backend() == "phone":
        return (f"A call is a live two-way conversation placed from {o}'s own phone by an AI voice that says it is {o}'s assistant, and it can listen and answer. "
                "For schedule_call write the GOAL (what a successful call achieves and when to stop) in `message`, and put every fact it may share "
                "(booking name, dates, limits, what not to agree to) in `context`. The voice knows nothing else and cannot ask you questions mid-call. "
                f"Never invent facts, never commit {o} to money or purchases he has not described, and never call emergency numbers.")
    return "A call is a one-way spoken message by an AI voice that announces itself; it cannot listen or converse, so say so if asked. In `message` write the exact words to say."


def lookup(name: str) -> list[dict]:
    """Search the contacts on the master's phone (read-only)."""
    try:
        r = subprocess.run([exe(), "lookup", f"{name}", "--json"], capture_output=True, text=True, timeout=45)
        return [m for m in json.loads(r.stdout or "[]") if m.get("number")]
    except Exception:  # noqa: BLE001
        return []


# -------------------------------------------------------------- live calls ----
def add_event(aid: int, t: float, speaker: str, text: str) -> None:
    with db() as c:
        c.execute("INSERT INTO call_events(action_id,t,speaker,text) VALUES (?,?,?,?)", (aid, t, speaker, text))


def events(aid: int) -> list[dict]:
    with db() as c:
        return [dict(r) for r in c.execute("SELECT t, speaker, text FROM call_events WHERE action_id=? ORDER BY id", (aid,))]


def start_call(aid: int, number: str, goal: str, meta: dict) -> tuple[str, str]:
    """Starts the call in the background and returns at once; a monitor thread follows it to the end."""
    try:
        minutes = max(1, min(15, int(meta.get("max_minutes") or 5)))
    except (TypeError, ValueError):
        minutes = 5
    cmd = [exe(), "call", number, f"--goal={goal}", "--yes", "--json", f"--max-minutes={minutes}", f"--owner={settings.owner_name}"]
    if meta.get("context"):
        cmd.append(f"--context={meta['context']}")     # `--x=value` form: a value can never be mistaken for a flag
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    PROCS[aid] = proc
    threading.Thread(target=_monitor, args=(aid, proc), daemon=True).start()
    return "Calling from your phone: the AI will talk with them. Watch it live in the call panel.", f"PHONE-{aid}"


def _monitor(aid: int, proc: subprocess.Popen) -> None:
    from . import calls
    tail: deque = deque(maxlen=15)

    def read_err() -> None:
        for raw in proc.stderr:
            line = raw.rstrip()
            if not line:
                continue
            tail.append(line)
            m = RE_TX.match(line)
            if m:
                add_event(aid, float(m.group(1)), m.group(2), m.group(3))
            elif line.startswith("Dialing"):
                calls._apply(aid, "ringing")
            elif line.startswith("Answered"):
                calls._apply(aid, "in-progress")

    t = threading.Thread(target=read_err, daemon=True)
    t.start()
    out = proc.stdout.read()
    rc = proc.wait()
    t.join(5)
    PROCS.pop(aid, None)
    res: dict = {}
    for line in reversed((out or "").strip().splitlines()):
        try:
            res = json.loads(line)
            break
        except ValueError:
            continue
    hung = aid in HUNG
    HUNG.discard(aid)
    ended, outcome = str(res.get("ended_by") or ""), res.get("outcome")
    if hung:
        status, note = "completed", "You ended the call." + (f" Outcome so far: {outcome}." if outcome else "")
    elif ended == "not answered":
        status, note = "no-answer", "Not answered."
    elif ended == "cancelled before dialing":
        status, note = "canceled", "Cancelled before dialing."
    elif res and ended in ("agent", "other side hung up", "time limit"):
        status, note = "completed", f"Outcome: {outcome or 'no summary'}. Ended by: {ended}."
    else:
        status, note = "failed", "Call failed: " + (ended or (tail[-1] if tail else f"exit code {rc}"))
    if res.get("transcript_file"):
        note += f" Transcript saved at {res['transcript_file']}."
    if res.get("transcript") and not events(aid):
        for e in res["transcript"]:
            add_event(aid, float(e.get("t") or 0), str(e.get("speaker") or "AI"), str(e.get("text") or ""))
    with db() as c:
        c.execute("UPDATE actions SET result=? WHERE id=?", (note[:600], aid))
    dur = res.get("duration_s")
    log("call_report", f"#{aid} {note[:160]}")
    try:   # Jarvis reports back in the chat, and it becomes part of what it remembers about this conversation
        from . import memory
        with db() as c:
            who = (c.execute("SELECT to_name FROM actions WHERE id=?", (aid,)).fetchone() or {"to_name": "them"})["to_name"]
        memory.save_message("assistant", f"The call with {who} has finished. {note}")
    except Exception:  # noqa: BLE001
        pass
    calls._apply(aid, status, int(float(dur)) if dur is not None else None)   # last write: the final status


def hangup(aid: int) -> bool:
    """Ends a live call: Ctrl-C to the tool (it hangs up politely), then force it if it does not stop."""
    p = PROCS.get(aid)
    if not p or p.poll() is not None:
        return False
    HUNG.add(aid)
    try:
        p.send_signal(signal.SIGINT) if os.name != "nt" else p.terminate()
    except Exception:  # noqa: BLE001
        p.terminate()

    def force() -> None:
        time.sleep(4)
        if p.poll() is None:
            p.terminate()
            adb = shutil.which("adb")
            if adb:
                try:
                    subprocess.run([adb, "shell", "input", "keyevent", "KEYCODE_ENDCALL"], timeout=8, capture_output=True)
                except Exception:  # noqa: BLE001
                    pass
    threading.Thread(target=force, daemon=True).start()
    return True
