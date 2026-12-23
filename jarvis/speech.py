"""Speech to text through any OpenAI-compatible service (Groq's free Whisper by default).

This is the fallback that makes the microphone work on any browser and on older computers: the browser only has to
record sound; the words are recognised here. Needs GROQ_API_KEY (or JARVIS_STT_URL + JARVIS_STT_KEY).
"""
import httpx

from .config import _env

MAX_BYTES = 12_000_000
MIN_BYTES = 1500
_MODEL: dict = {}


class SpeechError(RuntimeError):
    pass


def _base() -> tuple[str, str]:
    if _env("JARVIS_STT_URL"):
        return _env("JARVIS_STT_URL").rstrip("/"), _env("JARVIS_STT_KEY")
    if _env("GROQ_API_KEY"):
        return "https://api.groq.com/openai/v1", _env("GROQ_API_KEY")
    return "", ""


def ready() -> bool:
    return bool(_base()[0])


def _model(base: str, key: str) -> str:
    if _env("JARVIS_STT_MODEL"):
        return _env("JARVIS_STT_MODEL")
    if base in _MODEL:
        return _MODEL[base]
    try:
        data = httpx.get(base + "/models", headers={"Authorization": f"Bearer {key}"}, timeout=15).json()
        ids = [m.get("id", "") for m in (data.get("data") or [])]
    except Exception:  # noqa: BLE001
        ids = []
    ids = [i for i in ids if "whisper" in i.lower()]
    pick = next((i for p in ("large-v3-turbo", "large-v3", "whisper") for i in ids if p in i.lower()), "")
    if not pick:
        raise SpeechError("No speech model is available on that service. Set JARVIS_STT_MODEL in .env.")
    _MODEL[base] = pick
    return pick


def transcribe(audio: bytes, mime: str = "audio/webm", lang: str = "") -> str:
    base, key = _base()
    if not base:
        raise SpeechError("Voice input through the server needs a free GROQ_API_KEY (Settings), or use Chrome or Edge's built-in recognition.")
    if len(audio) < MIN_BYTES:
        raise SpeechError("That recording was too short to contain speech.")
    if len(audio) > MAX_BYTES:
        raise SpeechError("That recording is too long. Keep each turn under a minute.")
    ext = "ogg" if "ogg" in mime else "mp4" if ("mp4" in mime or "aac" in mime) else "wav" if "wav" in mime else "mp3" if "mpeg" in mime else "webm"
    data = {"model": _model(base, key), "response_format": "json", "temperature": "0", "prompt": "Jarvis. Leon."}
    if lang[:2].isalpha():
        data["language"] = lang[:2].lower()
    try:
        r = httpx.post(base + "/audio/transcriptions", headers={"Authorization": f"Bearer {key}"}, data=data,
                       files={"file": (f"speech.{ext}", audio, mime or "audio/webm")}, timeout=40)
    except httpx.HTTPError as e:
        raise SpeechError(f"Could not reach the speech service ({type(e).__name__}).")
    if r.status_code >= 300:
        why = {401: "rejected the key", 403: "rejected the key", 413: "says the recording is too large", 429: "rate limit reached"}.get(r.status_code, f"error {r.status_code}")
        raise SpeechError(f"The speech service {why}.")
    return str(r.json().get("text") or "").strip()
