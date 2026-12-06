"""Настройки бота: .env рядом с bot.py, переменные окружения имеют приоритет."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

BOT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BOT_DIR)


def _read_env(path: str) -> dict:
    values = {}
    if not os.path.exists(path):
        return values
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:]
            key, _, value = line.partition("=")
            value = value.strip().strip('"').strip("'")
            values[key.strip()] = value
    return values


def _ids(raw: str | None) -> set[int]:
    result = set()
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part:
            try:
                result.add(int(part))
            except ValueError:
                pass
    return result


OFF_VALUES = {"", "off", "no", "0", "disable", "disabled", "выкл", "нет"}


def _clock(raw: str | None, default: tuple[int, int] | None):
    if raw is None:
        return default
    if raw.strip().lower() in OFF_VALUES:
        return None
    try:
        hour, minute = raw.strip().split(":")
        return int(hour), int(minute)
    except (ValueError, AttributeError):
        return default


def _weekly(raw: str | None):
    text = (raw or "").strip()
    if text.lower() in OFF_VALUES:
        return None
    weekday = 0
    clock_raw = text
    if " " in text:
        day_name, clock_raw = text.split(None, 1)
        days = {"MON": 0, "TUE": 1, "WED": 2, "THU": 3, "FRI": 4, "SAT": 5, "SUN": 6}
        weekday = days.get(day_name.upper(), 0)
    clock = _clock(clock_raw, (10, 0))
    if clock is None:
        return None
    return (weekday, clock[0], clock[1])


@dataclass
class Config:
    token: str
    allowed_chat_ids: set[int] = field(default_factory=set)
    monitor_chats: set[int] = field(default_factory=set)
    admin_ids: set[int] = field(default_factory=set)
    tz_name: str = "Europe/Moscow"
    daily_at: tuple[int, int] | None = (9, 30)
    weekly_at: tuple[int, int, int] | None = (0, 10, 0)  # weekday, hour, minute
    only_invoice_topic: bool = True
    ai_demo: bool = False
    profile_sync: bool = False
    web_search: bool = True
    web_search_limit: int = 5
    web_model: str = "deepseek-flash"
    kb_refresh: tuple | None = (0, 8, 0)
    mail_user: str = "<MAIL_ACCOUNT>"
    mail_password: str = ""
    mail_imap_host: str = "imap.mail.ru"
    mail_imap_port: int = 993
    mail_check_at: tuple | None = (9, 0)
    mail_topic_name: str = "Почта"
    sales_check: tuple | None = (0, 10, 0)
    payroll_check_at: tuple | None = (9, 0)
    checklist_check: tuple | None = (0, 10, 0)
    deepseek_key: str = ""
    llm_key: str = ""
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-chat"
    sheets_url: str = ""
    sheets_token: str = ""
    ledger_dir: str = ""
    inbox_dir: str = ""
    data_dir: str = ""
    extra_kb_dirs: list[str] = field(default_factory=list)
    bot_dir: str = BOT_DIR
    root_dir: str = ROOT_DIR

    @property
    def mail_enabled(self) -> bool:
        return bool(self.mail_password)

    @property
    def ai_enabled(self) -> bool:
        return bool(self.llm_key)

    @property
    def db_path(self) -> str:
        return os.path.join(self.data_dir, "bot.db")


def load(bot_dir: str = BOT_DIR) -> Config:
    env = _read_env(os.path.join(bot_dir, ".env"))

    def get(key: str, default: str = "") -> str:
        return os.environ.get(key, env.get(key, default))

    extra = [p for p in get("KB_EXTRA_DIRS", "").split(":") if p.strip()]
    default_extra = os.path.expanduser("~/Documents/Бухгалтерия/ООО Результат")
    if not extra and os.path.isdir(default_extra):
        extra = [default_extra]

    return Config(
        token=get("BOT_TOKEN", "").strip(),
        allowed_chat_ids=_ids(get("ALLOWED_CHAT_IDS")),
        monitor_chats=_ids(get("MONITOR_CHATS")),
        admin_ids=_ids(get("ADMIN_IDS")),
        tz_name=get("TZ", "Europe/Moscow") or "Europe/Moscow",
        daily_at=_clock(get("DAILY_DIGEST", "09:30"), (9, 30)),
        weekly_at=_weekly(get("WEEKLY_DIGEST", "MON 10:00")),
        only_invoice_topic=get("ONLY_INVOICE_TOPIC", "1").strip().lower()
        not in ("0", "off", "no", "false", "нет"),
        ai_demo=get("AI_DEMO", "0").strip().lower() in ("1", "on", "yes", "true", "да"),
        profile_sync=get("PROFILE_SYNC", "0").strip().lower() in ("1", "on", "yes", "true", "да"),
        web_search=get("WEB_SEARCH", "1").strip().lower() not in ("0", "off", "no", "false", "нет"),
        web_search_limit=int(get("WEB_SEARCH_LIMIT", "5") or 5),
        web_model=get("WEB_MODEL", "deepseek-flash").strip() or "deepseek-flash",
        kb_refresh=_weekly(get("KB_REFRESH", "MON 08:00")),
        mail_user=get("MAIL_USER", "<MAIL_ACCOUNT>").strip(),
        mail_password=get("MAIL_PASSWORD", "").strip(),
        mail_imap_host=get("MAIL_IMAP_HOST", "imap.mail.ru").strip(),
        mail_imap_port=int(get("MAIL_IMAP_PORT", "993") or 993),
        mail_check_at=_clock(get("MAIL_CHECK_AT", "09:00"), (9, 0)),
        mail_topic_name=get("MAIL_TOPIC_NAME", "Почта").strip() or "Почта",
        sales_check=_weekly(get("SALES_DIGEST", "MON 10:00")),
        payroll_check_at=_clock(get("PAYROLL_CHECK_AT", "09:00"), (9, 0)),
        checklist_check=_weekly(get("CHECKLIST_DIGEST", "MON 10:00")),
        deepseek_key=(get("LLM_API_KEY") or get("DEEPSEEK_API_KEY", "")).strip(),
        llm_key=(get("LLM_API_KEY") or get("DEEPSEEK_API_KEY", "")).strip(),
        llm_base_url=get("LLM_BASE_URL", "https://api.deepseek.com").strip() or "https://api.deepseek.com",
        llm_model=get("LLM_MODEL", "deepseek-chat").strip() or "deepseek-chat",
        sheets_url=get("SHEETS_WEBHOOK_URL", "").strip(),
        sheets_token=get("SHEETS_TOKEN", "").strip(),
        ledger_dir=os.path.join(bot_dir, "учёт"),
        inbox_dir=os.path.join(bot_dir, "входящие"),
        data_dir=os.path.join(bot_dir, "data"),
        extra_kb_dirs=extra,
        bot_dir=bot_dir,
        root_dir=os.path.dirname(bot_dir),
    )


def local_now(tz_name: str):
    from datetime import datetime
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(tz_name))
    except Exception:
        from datetime import timezone, timedelta
        return datetime.now(timezone(timedelta(hours=3)))
