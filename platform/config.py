"""Конфигурация приложения. Секреты — только из .env или окружения."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent
DATA_DIR = Path(os.environ.get("APP_DATA", str(ROOT / "data" / "live")))
AUDIT_PATH = Path(os.environ.get("APP_AUDIT", str(ROOT / "data" / "finance.json")))
STATIC_DIR = APP_DIR / "static"
DB_PATH = Path(os.environ.get("APP_DB", str(APP_DIR / "data" / "app.db")))

ENV = os.environ.get("ENV", "development").strip().lower()
PRODUCTION = ENV in {"production", "prod"}

APP_NAME = "Финансы ООО «Результат»"
APP_SHORT = "Результат · Финансы"
COMPANY = "ООО «Результат»"
COMPANY_INN = "9734027066"
COMPANY_KPP = "773401001"

SESSION_HOURS = int(os.environ.get("SESSION_HOURS", "12"))
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"
TRUST_PROXY = os.environ.get("TRUST_PROXY", "0") == "1"
TRUSTED_HOSTS = [x.strip() for x in os.environ.get("TRUSTED_HOSTS", "").split(",") if x.strip()]
ENABLE_HSTS = os.environ.get("ENABLE_HSTS", "0") == "1"
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
INVITE_TTL_HOURS = int(os.environ.get("INVITE_TTL_HOURS", "168"))
COLLECTORS_ENABLED = os.environ.get("COLLECTORS_ENABLED", "1") != "0"
INGEST_TOKEN = os.environ.get("INGEST_TOKEN", "").strip()
CSRF_COOKIE = "fin_csrf"
SESSION_COOKIE = "fin_session"

ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "<EMAIL>")
ADMIN_NAME = os.environ.get("ADMIN_NAME", "Администратор")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

AI_PROVIDER = os.environ.get("AI_PROVIDER", "deepseek").strip().lower()
AI_API_KEY = os.environ.get("AI_API_KEY", "").strip()
AI_BASE_URL = os.environ.get("AI_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
AI_MODEL = os.environ.get("AI_MODEL", "deepseek-chat")
AI_MAX_TOKENS = int(os.environ.get("AI_MAX_TOKENS", "1600"))
AI_TIMEOUT = float(os.environ.get("AI_TIMEOUT", "45"))
CHAT_RATE_PER_HOUR = int(os.environ.get("CHAT_RATE_PER_HOUR", "40"))

APP_VERSION = "1.1.0"


def load_env() -> None:
    """Простой загрузчик .env: KEY=VALUE, без перезаписи окружения."""
    path = APP_DIR / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_env()

DB_PATH = Path(os.environ.get("APP_DB", str(APP_DIR / "data" / "app.db")))
DATA_DIR = Path(os.environ.get("APP_DATA", str(DATA_DIR)))
AUDIT_PATH = Path(os.environ.get("APP_AUDIT", str(AUDIT_PATH)))

# Перечитываем значения после .env
ENV = os.environ.get("ENV", ENV).strip().lower()
PRODUCTION = ENV in {"production", "prod"}
SESSION_HOURS = int(os.environ.get("SESSION_HOURS", str(SESSION_HOURS)))
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"
TRUST_PROXY = os.environ.get("TRUST_PROXY", "0") == "1"
TRUSTED_HOSTS = [x.strip() for x in os.environ.get("TRUSTED_HOSTS", "").split(",") if x.strip()]
ENABLE_HSTS = os.environ.get("ENABLE_HSTS", "0") == "1"
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
INVITE_TTL_HOURS = int(os.environ.get("INVITE_TTL_HOURS", str(INVITE_TTL_HOURS)))
COLLECTORS_ENABLED = os.environ.get("COLLECTORS_ENABLED", "1") != "0"
INGEST_TOKEN = os.environ.get("INGEST_TOKEN", "").strip()
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", ADMIN_EMAIL)
ADMIN_NAME = os.environ.get("ADMIN_NAME", ADMIN_NAME)
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", ADMIN_PASSWORD)
AI_PROVIDER = os.environ.get("AI_PROVIDER", AI_PROVIDER).strip().lower()
AI_API_KEY = os.environ.get("AI_API_KEY", AI_API_KEY).strip()
AI_BASE_URL = os.environ.get("AI_BASE_URL", AI_BASE_URL).rstrip("/")
AI_MODEL = os.environ.get("AI_MODEL", AI_MODEL)
AI_MAX_TOKENS = int(os.environ.get("AI_MAX_TOKENS", str(AI_MAX_TOKENS)))
AI_TIMEOUT = float(os.environ.get("AI_TIMEOUT", str(AI_TIMEOUT)))
CHAT_RATE_PER_HOUR = int(os.environ.get("CHAT_RATE_PER_HOUR", str(CHAT_RATE_PER_HOUR)))


def ensure_secret() -> str:
    """Локальный секрет для служебных нужд; не является паролем."""
    path = APP_DIR / ".app-secret"
    if path.exists():
        return path.read_text().strip()
    value = secrets.token_urlsafe(32)
    path.write_text(value + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return value

READ_TOKEN = os.environ.get("READ_TOKEN", "").strip()

WRITE_TOKEN = os.environ.get("WRITE_TOKEN", "").strip()
