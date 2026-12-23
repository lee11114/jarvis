"""Brains. Free OpenAI-compatible services, a local model, or Claude, tried in order with automatic fallback.

Whichever brain answers, the same tools, memory, voice-lock and approval gate apply: a brain only ever
*drafts*; nothing is sent until the master approves it.
"""
import json
import time

import httpx

from .config import _env, settings


class BrainError(RuntimeError):
    pass


PRESETS = {
    "groq": dict(label="Groq", base="https://api.groq.com/openai/v1", key="GROQ_API_KEY", prefer=("llama-3.3-70b", "llama-3.1-70b", "gpt-oss", "llama")),
    "cerebras": dict(label="Cerebras", base="https://api.cerebras.ai/v1", key="CEREBRAS_API_KEY", prefer=("llama-3.3-70b", "gpt-oss", "llama", "qwen")),
    "gemini": dict(label="Gemini", base="https://generativelanguage.googleapis.com/v1beta/openai", key="GEMINI_API_KEY", prefer=("2.5-flash", "flash", "gemini")),
    "openrouter": dict(label="OpenRouter (free)", base="https://openrouter.ai/api/v1", key="OPENROUTER_API_KEY", prefer=("llama-3.3", "qwen", "gemini", "deepseek", "gpt-oss"), free=True),
    "ollama": dict(label="Ollama (local)", prefer=()),
    "custom": dict(label="Custom", prefer=()),
    "openjarvis": dict(label="OpenJarvis (local)", prefer=()),
}
ORDER = "groq,cerebras,gemini,openrouter,ollama,custom,openjarvis,claude"
SKIP = ("whisper", "tts", "guard", "embed", "orpheus", "playai", "moderation", "rerank", "image", "vision-preview")
CACHE: dict = {}          # (provider, base) -> chosen model id
STATE: dict = {}          # provider -> {"ok": ts, "err": text}
LAST = {"name": None}


def label(name: str) -> str:
    if name == "claude":
        return "Claude"
    if name == "custom" and _env("CUSTOM_AI_NAME"):
        return _env("CUSTOM_AI_NAME")
    return PRESETS.get(name, {}).get("label", name)


def _spec(name: str) -> dict:
    p = PRESETS[name]
    if name == "ollama":
        base, key = _env("OLLAMA_URL", "http://127.0.0.1:11434/v1"), _env("OLLAMA_API_KEY")
    elif name == "custom":
        base, key = _env("CUSTOM_AI_URL"), _env("CUSTOM_AI_KEY")
    elif name == "openjarvis":
        base, key = _env("OPENJARVIS_URL"), _env("OPENJARVIS_API_KEY")
        base = base.rstrip("/")
        if base and not base.endswith("/v1"):
            base += "/v1"
    else:
        base, key = p["base"], _env(p["key"])
    model = _env("CUSTOM_AI_MODEL" if name == "custom" else name.upper() + "_MODEL")
    return {"name": name, "label": label(name), "base": base.rstrip("/"), "key": key, "model": model, "prefer": p["prefer"], "free": p.get("free", False)}


def configured(name: str) -> bool:
    if name == "claude":
        return bool(settings.api_key)
    s = _spec(name)
    if name == "ollama":
        return bool(s["model"] or (s["key"] and _env("OLLAMA_URL")))   # local needs a model; the cloud needs its URL and key
    if name in ("custom", "openjarvis"):
        return bool(s["base"])
    return bool(s["key"])


def chain() -> list[str]:
    b = settings.brain
    if b == "claude" or b in PRESETS:
        return [b]                                  # explicit choice: that one only
    names = [n.strip() for n in _env("JARVIS_BRAIN_ORDER", ORDER).split(",") if n.strip()]
    return [n for n in names if (n in PRESETS or n == "claude") and configured(n)]


def pick() -> str:
    c = chain()
    return c[0] if c else "claude"


def ready() -> bool:
    c = chain()
    return bool(c) and configured(c[0])


def note_ok(name: str) -> None:
    STATE[name] = {"ok": time.time(), "err": ""}
    LAST["name"] = name


def note_fail(name: str, err: str) -> None:
    STATE[name] = {**STATE.get(name, {}), "err": err[:200]}


def status() -> list[dict]:
    names = chain()
    rest = [n for n in list(PRESETS) + ["claude"] if n not in names]
    return [{"name": n, "label": label(n), "ready": n in names and configured(n), "active": bool(names) and n == names[0],
             "last_used": n == LAST["name"], "error": STATE.get(n, {}).get("err", "")} for n in names + rest]


# ------------------------------------------------------------------ calling ----
def _headers(s: dict) -> dict:
    return {"Authorization": f"Bearer {s['key']}"} if s["key"] else {}


def _unreachable(s: dict, e: Exception) -> BrainError:
    hint = {"openjarvis": " Start it with: jarvis serve --port 8222", "ollama": " Is Ollama running? (ollama serve)"}.get(s["name"], "")
    return BrainError(f"Cannot reach {s['label']} at {s['base']} ({type(e).__name__}).{hint}")


def _fail(s: dict, r) -> BrainError:
    why = {401: "rejected the key", 403: "rejected the key", 404: "does not know that model (clear the *_MODEL setting)", 429: "rate limit reached"}.get(r.status_code, f"service error {r.status_code}")
    CACHE.pop((s["name"], s["base"]), None)
    return BrainError(f"{s['label']} {why}: {str(r.text)[:160]}")


def ping(name: str) -> dict:
    """One tiny request to prove a brain works, and how fast it is."""
    t0 = time.time()
    try:
        if name == "claude":
            if not settings.api_key:
                raise BrainError("Claude is not set up yet (ANTHROPIC_API_KEY).")
            import anthropic
            r = anthropic.Anthropic(api_key=settings.api_key).messages.create(model=settings.model, max_tokens=8, messages=[{"role": "user", "content": "Reply with the single word OK."}])
            model, text = settings.model, "".join(b.text for b in r.content if b.type == "text")
        else:
            if name not in PRESETS:
                raise BrainError("Unknown brain.")
            s = _spec(name)
            if not configured(name):
                raise BrainError(f"{s['label']} is not set up yet.")
            model = _model(s)
            r = httpx.post(s["base"] + "/chat/completions", headers=_headers(s), timeout=30,
                           json={"model": model, "messages": [{"role": "user", "content": "Reply with the single word OK."}], "max_tokens": 8, "temperature": 0})
            if r.status_code >= 300:
                raise _fail(s, r)
            text = r.json()["choices"][0]["message"].get("content") or ""
        return {"ok": True, "ms": int((time.time() - t0) * 1000), "model": model, "reply": text.strip()[:40], "error": ""}
    except httpx.HTTPError as e:
        return {"ok": False, "ms": int((time.time() - t0) * 1000), "model": "", "reply": "", "error": f"Cannot reach the service ({type(e).__name__})."}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "ms": int((time.time() - t0) * 1000), "model": "", "reply": "", "error": str(e)[:200]}


def _model(s: dict) -> str:
    if s["model"]:
        return s["model"]
    key = (s["name"], s["base"])
    if key in CACHE:
        return CACHE[key]
    try:
        r = httpx.get(s["base"] + "/models", headers=_headers(s), timeout=20)
        data = r.json()
    except httpx.HTTPError as e:
        raise _unreachable(s, e)
    except ValueError:
        raise BrainError(f"{s['label']} did not return a model list. Set {s['name'].upper()}_MODEL in .env.")
    items = (data.get("data") or data.get("models") or []) if isinstance(data, dict) else data
    models = [m for m in items if isinstance(m, (dict, str))]
    if s["free"]:                                    # OpenRouter: only free models that can use tools
        models = [m for m in models if isinstance(m, dict) and str(m.get("id", "")).endswith(":free")
                  and "tools" in (m.get("supported_parameters") or ["tools"])]
    ids = [(m.get("id") or m.get("name") or "") if isinstance(m, dict) else m for m in models]
    ids = [i.removeprefix("models/") for i in ids if i and not any(x in i.lower() for x in SKIP)]
    if not ids:
        raise BrainError(f"{s['label']} has no usable model available. Set {s['name'].upper()}_MODEL in .env.")
    chosen = next((i for p in s["prefer"] for i in ids if p in i.lower()), ids[0])
    CACHE[key] = chosen
    return chosen


def chat_compat(name: str, system: str, history: list[dict], tools: list[dict], run_tool, created: list[int], rounds: int = 10, deadline: float | None = None) -> str:
    s = _spec(name)
    if not s["base"]:
        raise BrainError("OPENJARVIS_URL is not set. Start OpenJarvis (jarvis serve --port 8222) and add its address to .env."
                         if name == "openjarvis" else f"{s['label']} is not configured.")
    if not s["key"] and name in ("groq", "cerebras", "gemini", "openrouter"):
        raise BrainError(f"{s['label']} needs {PRESETS[name]['key']} in .env.")
    model = _model(s)
    fn_tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}} for t in tools]
    messages = [{"role": "system", "content": system}] + [{"role": m["role"], "content": m["content"]} for m in history]
    for _ in range(rounds):
        left = None if deadline is None else deadline - time.monotonic()
        final = left is not None and left < 7          # no time for more research: make it answer now
        body = {"model": model, "messages": messages + ([{"role": "user", "content": "Time is nearly up. Answer now, briefly, with what you have."}] if final else []),
                "max_tokens": 450 if deadline is not None else 1024, "temperature": 0.3}
        if not final:
            body["tools"] = fn_tools
        try:
            r = httpx.post(s["base"] + "/chat/completions", headers=_headers(s), timeout=180 if left is None else max(4, min(60, left)), json=body)
        except httpx.HTTPError as e:
            raise _unreachable(s, e)
        if r.status_code >= 300:
            raise _fail(s, r)
        msg = r.json()["choices"][0]["message"]
        calls = msg.get("tool_calls") or []
        if not calls:
            return (msg.get("content") or "").strip()
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for tc in calls:
            fn = tc.get("function", {})
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            messages.append({"role": "tool", "tool_call_id": tc.get("id", ""), "name": fn.get("name", ""),
                             "content": run_tool(fn.get("name", ""), args if isinstance(args, dict) else {}, created)})
    return ""
