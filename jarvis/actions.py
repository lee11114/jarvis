"""The approval gate. Nothing leaves Jarvis unless it passes through here."""
import json
from datetime import datetime, timezone

from .channels import deliver
from .config import settings
from .db import db, log, now_iso


def parse_when(value: str | None) -> str | None:
    """ISO 8601 -> UTC string. Times without an offset are read in the owner's timezone."""
    if not value:
        return None
    dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=settings.tz)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def create(kind: str, to_name: str, to_addr: str, subject: str, body: str, send_at: str | None, meta: dict | None = None) -> int:
    with db() as c:
        cur = c.execute(
            "INSERT INTO actions(kind,to_name,to_addr,subject,body,send_at,status,created_at,meta)"
            " VALUES (?,?,?,?,?,?, 'pending', ?, ?)",
            (kind, to_name, to_addr, subject, body, parse_when(send_at), now_iso(), json.dumps(meta) if meta else None),
        )
        aid = cur.lastrowid
    log("action_created", f"#{aid} {kind} -> {to_addr}")
    return aid


def get(aid: int) -> dict | None:
    with db() as c:
        r = c.execute("SELECT * FROM actions WHERE id=?", (aid,)).fetchone()
        return dict(r) if r else None


def list_actions(limit: int = 100) -> list[dict]:
    with db() as c:
        rows = c.execute(
            "SELECT * FROM actions ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END,"
            " COALESCE(send_at,created_at) DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def annotate(aid: int, note: str) -> None:
    with db() as c:
        c.execute("UPDATE actions SET result=? WHERE id=? AND status='pending'", (note, aid))


def _transition(aid: int, frm: tuple, to: str) -> bool:
    marks = ",".join("?" * len(frm))
    with db() as c:
        n = c.execute(
            f"UPDATE actions SET status=?, decided_at=? WHERE id=? AND status IN ({marks})",
            (to, now_iso(), aid, *frm),
        ).rowcount
    if n:
        log(f"action_{to}", f"#{aid}")
    return n > 0


def approve(aid: int) -> bool:
    return _transition(aid, ("pending",), "approved")


def reject(aid: int) -> bool:
    return _transition(aid, ("pending", "approved"), "rejected")


def edit(aid: int, subject: str | None, body: str | None, send_at: str | None) -> bool:
    with db() as c:
        a = c.execute("SELECT status FROM actions WHERE id=?", (aid,)).fetchone()
        if not a or a["status"] not in ("pending", "approved"):
            return False
        if subject is not None:
            c.execute("UPDATE actions SET subject=? WHERE id=?", (subject, aid))
        if body is not None:
            c.execute("UPDATE actions SET body=? WHERE id=?", (body, aid))
        if send_at is not None:
            c.execute("UPDATE actions SET send_at=? WHERE id=?", (parse_when(send_at), aid))
        # Any edit to an approved action sends it back for a fresh look.
        c.execute("UPDATE actions SET status='pending' WHERE id=? AND status='approved'", (aid,))
    log("action_edited", f"#{aid}")
    return True


def _execute(row: dict) -> None:
    aid = row["id"]
    with db() as c:  # atomic claim: two ticks can never double-send
        claimed = c.execute("UPDATE actions SET status='sending' WHERE id=? AND status='approved'", (aid,)).rowcount
    if not claimed:
        return
    with db() as c:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
        used = c.execute("SELECT COUNT(*) n FROM actions WHERE status='sent' AND executed_at>=?", (today,)).fetchone()["n"]
    if settings.daily_limit and used >= settings.daily_limit:
        with db() as c:
            c.execute("UPDATE actions SET status='failed', result=?, executed_at=? WHERE id=?",
                      (f"Daily safety limit of {settings.daily_limit} messages reached. Raise JARVIS_DAILY_LIMIT if intended.",
                       now_iso(), aid))
        log("action_failed", f"#{aid} daily limit")
        return
    try:
        result, ext = deliver(row["kind"], row["to_addr"], row["subject"] or "", row["body"], aid, json.loads(row["meta"]) if row.get("meta") else None)
        if row["kind"] == "call" and not ext:
            ext = f"DRYRUN-{aid}"      # simulated call: the live view still plays it out
        status = "sent"
    except Exception as e:  # noqa: BLE001 - report every failure to the user
        result, ext, status = f"{type(e).__name__}: {e}", None, "failed"
    with db() as c:
        c.execute("UPDATE actions SET status=?, result=?, executed_at=?, ext_id=?, call_status=? WHERE id=?",
                  (status, result, now_iso(), ext, "queued" if (status == "sent" and row["kind"] == "call") else None, aid))
    log(f"action_{status}", f"#{aid} {result}")


def run_due() -> int:
    with db() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM actions WHERE status='approved' AND (send_at IS NULL OR send_at<=?)", (now_iso(),))]
    for r in rows:
        _execute(r)
    return len(rows)
