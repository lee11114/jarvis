"""Voice-lock: Jarvis ignores everyone until the master says the passphrase.

Checked by the server, never by the model: the phrase is not stored in the chat history,
not sent to Claude, and while locked no model call is made at all.
"""
import hmac
import re
import time

from .config import settings

_until = 0.0  # monotonic deadline; resets to locked on every restart


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split())


def _same(a: str, b: str) -> bool:
    return bool(a) and hmac.compare_digest(a.encode(), b.encode())


def enabled() -> bool:
    return bool(_norm(settings.passphrase))


def _strip_name(m: str) -> str:
    for name in ("jarvis ", "javis "):  # the old spelling keeps working
        if m.startswith(name):
            return m[len(name):]
    return m


def matches(msg: str) -> bool:
    return enabled() and _same(_strip_name(_norm(msg)), _norm(settings.passphrase))


def matches_lock(msg: str) -> bool:
    p = _norm(settings.passphrase)
    if not p.endswith("online"):
        return False
    return _same(_strip_name(_norm(msg)), p[: -len("online")] + "offline")


def unlock() -> None:
    global _until
    _until = time.monotonic() + settings.unlock_minutes * 60


def lock() -> None:
    global _until
    _until = 0.0


def is_unlocked() -> bool:
    return (not enabled()) or time.monotonic() < _until


def touch() -> None:
    """Sliding window: activity keeps the session open."""
    if enabled() and is_unlocked():
        unlock()
