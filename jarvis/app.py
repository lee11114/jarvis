import hmac
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import actions, auth, brain, calls, engines, envfile, memory, places, speech, tele, web
from .config import settings
from .db import db, init_db

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    memory.seed_core()
    places.load_last()
    sched = BackgroundScheduler(timezone="UTC")
    sched.add_job(actions.run_due, "interval", seconds=15, max_instances=1, coalesce=True)
    sched.add_job(calls.poll, "interval", seconds=2, max_instances=1, coalesce=True)
    sched.start()
    try:
        yield
    finally:
        sched.shutdown(wait=False)


app = FastAPI(title="Jarvis", lifespan=lifespan)


@app.middleware("http")
async def require_token(request: Request, call_next):
    token = settings.access_token
    if token and request.url.path.startswith("/api/") and request.url.path != "/api/health":
        sent = request.headers.get("x-jarvis-token", "")
        if not hmac.compare_digest(sent, token):
            return JSONResponse({"detail": "Access token required."}, status_code=401)
    return await call_next(request)


class ChatIn(BaseModel):
    message: str
    voice: bool = False


class SettingsIn(BaseModel):
    values: dict[str, str]


class TestIn(BaseModel):
    name: str


SETTING_KEYS = {
    "GROQ_API_KEY": ("Groq", "https://console.groq.com/keys"), "GEMINI_API_KEY": ("Gemini", "https://aistudio.google.com/apikey"),
    "CEREBRAS_API_KEY": ("Cerebras", "https://cloud.cerebras.ai"), "OPENROUTER_API_KEY": ("OpenRouter", "https://openrouter.ai/keys"),
    "ANTHROPIC_API_KEY": ("Claude", "https://console.anthropic.com/settings/keys"), "BRAVE_API_KEY": ("Brave Search", "https://brave.com/search/api/"),
    "OLLAMA_MODEL": ("Ollama model (local)", "https://ollama.com"), "OLLAMA_URL": ("Ollama address (cloud: https://ollama.com/v1)", ""), "OLLAMA_API_KEY": ("Ollama cloud key", "https://ollama.com/settings/keys"), "CUSTOM_AI_URL": ("Custom AI address", ""), "CUSTOM_AI_KEY": ("Custom AI key", ""),
}


class EditIn(BaseModel):
    subject: str | None = None
    body: str | None = None
    send_at: str | None = None


def _require_unlocked():
    if not auth.is_unlocked():
        raise HTTPException(423, "Jarvis is locked. Say your passphrase to Jarvis first.")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/state")
def state():
    with db() as c:
        activity = [dict(r) for r in c.execute("SELECT * FROM log ORDER BY id DESC LIMIT 30")]
    return {
        "owner": settings.owner_name,
        "timezone": settings.tz.key,
        "ai_ready": engines.ready(),
        "engine": engines.pick(),
        "stt_ready": speech.ready(),
        "place_id": places.LAST["id"],
        "voice_seconds": settings.voice_seconds,
        "brains": engines.status(),
        "web_ready": web.enabled(),
        "call_backend": tele.backend(),
        "tele": tele.summary(),
        "web_today": web.count_today(),
        "lessons": memory.list_lessons(),
        "email_live": settings.smtp_configured,
        "lock_enabled": auth.enabled(),
        "unlocked": auth.is_unlocked(),
        "phone_live": settings.twilio_configured,
        "actions": actions.list_actions(),
        "facts": memory.all_facts(),
        "contacts": memory.all_contacts(),
        "activity": activity,
        "history": memory.recent_messages(40),
    }


@app.post("/api/chat")
def chat(body: ChatIn):
    text = body.message.strip()
    if not text:
        raise HTTPException(400, "Say something first.")
    try:
        return brain.chat(text, voice=body.voice)
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"The AI service failed: {type(e).__name__}: {e}")


@app.post("/api/actions/{aid}/approve")
def approve(aid: int):
    _require_unlocked()
    if not actions.approve(aid):
        raise HTTPException(409, "Only pending actions can be approved.")
    actions.run_due()  # immediate sends should not wait for the next tick
    return actions.get(aid)


@app.get("/api/calls/active")
def active_calls():
    return {"calls": calls.active()}


@app.get("/api/calls/{aid}/transcript")
def call_transcript(aid: int):
    a = actions.get(aid)
    if not a or a["kind"] != "call":
        raise HTTPException(404, "No such call.")
    return {"events": tele.events(aid), "outcome": a["result"] or ""}


@app.post("/api/actions/{aid}/hangup")
def hangup(aid: int):
    """Ending a call is a safety control, so it works even while locked."""
    try:
        ok = calls.hangup(aid)
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    if not ok:
        raise HTTPException(409, "There is no live call to end.")
    return actions.get(aid)


@app.post("/api/actions/{aid}/reject")
def reject(aid: int):
    if not actions.reject(aid):
        raise HTTPException(409, "This action can no longer be cancelled.")
    return actions.get(aid)


@app.patch("/api/actions/{aid}")
def edit(aid: int, body: EditIn):
    _require_unlocked()
    try:
        ok = actions.edit(aid, body.subject, body.body, body.send_at)
    except ValueError:
        raise HTTPException(400, "Time must look like 2026-12-14T09:00:00.")
    if not ok:
        raise HTTPException(409, "This action can no longer be edited.")
    return actions.get(aid)


@app.post("/api/lessons/{lid}/accept")
def accept_lesson(lid: int):
    _require_unlocked()   # only the verified master decides what Jarvis keeps
    if not memory.decide_lesson(lid, True):
        raise HTTPException(409, "This lesson was already decided.")
    return {"ok": True}


@app.post("/api/lessons/{lid}/reject")
def reject_lesson(lid: int):
    if not memory.decide_lesson(lid, False):
        raise HTTPException(409, "This lesson was already decided.")
    return {"ok": True}


@app.get("/api/places/search")
def place_search(q: str, r: int = 200, pick: int = 0):
    _require_unlocked()
    try:
        return places.search(q, r, pick)
    except places.PlaceError as e:
        raise HTTPException(404, str(e))


@app.get("/api/places/recent")
def place_recent():
    return {"places": places.recent()}


@app.get("/api/places/{pid}")
def place_get(pid: int):
    d = places.get(pid)
    if not d:
        raise HTTPException(404, "No such place.")
    return d


@app.post("/api/transcribe")
async def transcribe(request: Request):
    """Works while locked on purpose: the master may unlock Jarvis by voice. Only /api/chat acts on the words."""
    audio = await request.body()
    try:
        return {"text": speech.transcribe(audio, request.headers.get("content-type", "audio/webm"), request.query_params.get("lang", ""))}
    except speech.SpeechError as e:
        raise HTTPException(413 if "too long" in str(e) else 503 if "needs a free" in str(e) else 422, str(e))


def _settings_view() -> dict:
    keys = {}
    for k, (label, link) in SETTING_KEYS.items():
        v = os.environ.get(k, "").strip()
        keys[k] = {"label": label, "link": link, "set": bool(v), "hint": ("\u2026" + v[-4:]) if v and k.endswith("_KEY") and len(v) >= 12 else ""}
    return {"keys": keys, "env_file": str(envfile.env_path().resolve()), "stt_ready": speech.ready()}


@app.get("/api/settings")
def get_settings():
    return _settings_view()


@app.post("/api/settings")
def save_settings(body: SettingsIn):
    # Not behind _require_unlocked: this only configures which AI service Jarvis thinks with, and the
    # dashboard's own state is already readable without unlocking, so this gate was adding a trap for
    # a brand-new install (Settings opens itself on first run, before anyone has said the passphrase)
    # without adding real protection.
    clean = {}
    for k, v in body.values.items():
        if k not in SETTING_KEYS:
            raise HTTPException(400, f"{k} cannot be changed here.")
        v = (v or "").strip()
        if v and not re.fullmatch(r"[A-Za-z0-9_\-.:/@+=]{1,400}", v):
            raise HTTPException(400, f"That value for {k} has characters a key never contains. Paste only the key.")
        clean[k] = v
    envfile.set_values(clean)
    engines.CACHE.clear()
    return _settings_view()


@app.post("/api/brains/test")
def test_brain(body: TestIn):
    return engines.ping(body.name)


@app.delete("/api/facts/{fact_id}")
def delete_fact(fact_id: int):
    f = memory.get_fact(fact_id)
    if f and f["category"] == "core":
        raise HTTPException(403, "This is part of who Jarvis is and cannot be removed.")
    if not memory.forget(fact_id):
        raise HTTPException(404, "No such fact.")
    return {"ok": True}
