import os
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # optional
    pass


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


class Settings:
    """Reads the environment lazily so tests and .env changes just work."""

    @property
    def data_dir(self) -> Path:
        p = Path(_env("JARVIS_DATA_DIR", "./data"))
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def db_path(self) -> str:
        return str(self.data_dir / "jarvis.db")

    @property
    def owner_name(self) -> str:
        return _env("JARVIS_OWNER_NAME", "Leon")

    @property
    def tz(self) -> ZoneInfo:
        try:
            return ZoneInfo(_env("JARVIS_TZ", "UTC"))
        except Exception:
            return ZoneInfo("UTC")

    @property
    def model(self) -> str:
        return _env("JARVIS_MODEL", "claude-sonnet-5-5")

    @property
    def api_key(self) -> str:
        return _env("ANTHROPIC_API_KEY")

    @property
    def access_token(self) -> str:
        return _env("JARVIS_ACCESS_TOKEN")

    @property
    def brain(self) -> str:
        return _env("JARVIS_BRAIN", "auto").lower()

    @property
    def openjarvis_url(self) -> str:
        return _env("OPENJARVIS_URL")

    @property
    def openjarvis_model(self) -> str:
        return _env("OPENJARVIS_MODEL")

    @property
    def openjarvis_key(self) -> str:
        return _env("OPENJARVIS_API_KEY")

    @property
    def web_on(self) -> bool:
        return _env("JARVIS_WEB", "on").lower() not in ("off", "0", "false", "no")

    @property
    def web_limit(self) -> int:
        try:
            return max(0, int(_env("JARVIS_WEB_LIMIT", "0")))     # 0 = no limit
        except ValueError:
            return 0

    @property
    def search_provider(self) -> str:
        p = _env("JARVIS_SEARCH", "auto").lower()
        return p if p in ("brave", "duckduckgo") else ("brave" if _env("BRAVE_API_KEY") else "duckduckgo")

    @property
    def voice_seconds(self) -> int:
        try:
            return max(8, min(60, int(_env("JARVIS_VOICE_SECONDS", "25"))))   # live chat answers inside this budget
        except ValueError:
            return 25

    @property
    def passphrase(self) -> str:
        return _env("JARVIS_PASSPHRASE")

    @property
    def unlock_minutes(self) -> int:
        try:
            return max(1, int(_env("JARVIS_UNLOCK_MINUTES", "30")))
        except ValueError:
            return 30

    @property
    def twilio_configured(self) -> bool:
        return bool(_env("TWILIO_ACCOUNT_SID") and _env("TWILIO_AUTH_TOKEN") and _env("TWILIO_FROM"))

    @property
    def daily_limit(self) -> int:
        try:
            return max(0, int(_env("JARVIS_DAILY_LIMIT", "0")))   # 0 = no limit
        except ValueError:
            return 0

    @property
    def smtp_configured(self) -> bool:
        return bool(_env("SMTP_HOST") and _env("SMTP_USER") and _env("SMTP_PASSWORD"))


settings = Settings()
