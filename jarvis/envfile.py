"""Saves keys to the .env file (so they survive restarts) and applies them to the running app at once."""
import os
import re
from pathlib import Path


def env_path() -> Path:
    return Path(os.environ.get("JARVIS_ENV_FILE", ".env"))


def set_values(values: dict) -> None:
    """A blank value removes the key. Comments and unrelated lines are kept."""
    p = env_path()
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    out, done = [], set()
    for line in lines:
        m = re.match(r"^\s*([A-Z][A-Z0-9_]*)\s*=", line)
        if m and m.group(1) in values:
            k = m.group(1)
            if k not in done and values[k] != "":
                out.append(f"{k}={values[k]}")
            done.add(k)
        else:
            out.append(line)
    for k, v in values.items():
        if k not in done and v != "":
            out.append(f"{k}={v}")
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    for k, v in values.items():
        if v:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)
