"""Понимание русских дат и времени: «завтра в 15:00», «через 2 часа», «до 20.11».

Возвращает timezone-aware datetime в той же зоне, что и now.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

MONTHS = {
    "января": 1, "январь": 1, "янв": 1,
    "февраля": 2, "февраль": 2, "фев": 2,
    "марта": 3, "март": 3, "мар": 3,
    "апреля": 4, "апрель": 4, "апр": 4,
    "мая": 5, "май": 5,
    "июня": 6, "июнь": 6, "июн": 6,
    "июля": 7, "июль": 7, "июл": 7,
    "августа": 8, "август": 8, "авг": 8,
    "сентября": 9, "сентябрь": 9, "сен": 9, "сент": 9,
    "октября": 10, "октябрь": 10, "окт": 10,
    "ноября": 11, "ноябрь": 11, "ноя": 11, "нояб": 11,
    "декабря": 12, "декабрь": 12, "дек": 12,
}

_TIME_RE = re.compile(r"(?:^|\s)(?:в\s+)?(\d{1,2}):(\d{2})(?=\s|$)")
_DOT_DATE_RE = re.compile(r"(?:^|\s)(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?(?=\s|$)")
_WORD_DATE_RE = re.compile(
    r"(?:^|\s)(\d{1,2})\s+(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")(?:\s+(\d{4}))?(?=\s|$)"
)
_REL_RE = re.compile(
    r"через\s+(\d+)\s*(минут(?:у|ы)?|мин|м|час(?:а|ов)?|ч|день|дня|дней|дн|д|недел(?:ю|и|ь))\b"
)


def _norm(text: str) -> str:
    return text.lower().replace("ё", "е").strip()


def _extract_time(text: str):
    """Ищет HH:MM, возвращает (час, минута, текст без времени)."""
    match = _TIME_RE.search(text)
    if not match:
        return None, None, text
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None, None, text
    cleaned = text[: match.start()] + " " + text[match.end():]
    return hour, minute, cleaned


def _at(now: datetime, year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    return now.replace(year=year, month=month, day=day, hour=hour, minute=minute, second=0, microsecond=0)


def parse_when(text: str, now: datetime, default_hour: int = 10, default_minute: int = 0):
    """Разбирает начало/остаток строки.

    Возвращает (datetime | None, остаток текста). Если распознать не удалось —
    (None, исходный текст).
    """
    raw = _norm(text)
    if not raw:
        return None, text
    hour, minute, work = _extract_time(raw)
    has_time = hour is not None

    # 1. «через 2 часа», «через 30 минут», «через 3 дня»
    match = _REL_RE.search(work)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        if unit.startswith(("час", "ч")):
            result = now + timedelta(hours=amount)
        elif unit.startswith(("недел",)):
            result = now + timedelta(weeks=amount)
        elif unit.startswith(("день", "дня", "дней", "дн", "д")):
            result = now + timedelta(days=amount)
        else:
            result = now + timedelta(minutes=amount)
        rest = work[: match.start()] + " " + work[match.end():]
        return result, rest.strip(" ,.;")

    # 2. «сегодня», «завтра», «послезавтра»
    day_shift = None
    for word, shift in (("послезавтра", 2), ("завтра", 1), ("сегодня", 0)):
        pattern = re.compile(r"(?:^|\s)" + word + r"(?=\s|$)")
        found = pattern.search(work)
        if found:
            day_shift = shift
            work = work[: found.start()] + " " + work[found.end():]
            break
    if day_shift is not None:
        base = now + timedelta(days=day_shift)
        return _at(now, base.year, base.month, base.day,
                   hour if has_time else default_hour,
                   minute if has_time else default_minute), work.strip(" ,.;")

    # 3. «20.11» / «20.11.2026»
    match = _DOT_DATE_RE.search(work)
    if match:
        day, month = int(match.group(1)), int(match.group(2))
        year = int(match.group(3) or now.year)
        if year < 100:
            year += 2000
        try:
            result = _at(now, year, month, day,
                         hour if has_time else default_hour,
                         minute if has_time else default_minute)
        except ValueError:
            return None, text
        if not match.group(3) and result < now - timedelta(days=1):
            try:
                result = result.replace(year=year + 1)
            except ValueError:
                pass
        rest = work[: match.start()] + " " + work[match.end():]
        return result, rest.strip(" ,.;")

    # 4. «20 ноября» / «20 ноября 2026»
    match = _WORD_DATE_RE.search(work)
    if match:
        day, month_word = int(match.group(1)), match.group(2)
        year = int(match.group(3) or now.year)
        try:
            result = _at(now, year, MONTHS[month_word], day,
                         hour if has_time else default_hour,
                         minute if has_time else default_minute)
        except ValueError:
            return None, text
        if not match.group(3) and result < now - timedelta(days=1):
            try:
                result = result.replace(year=year + 1)
            except ValueError:
                pass
        rest = work[: match.start()] + " " + work[match.end():]
        return result, rest.strip(" ,.;")

    # 5. только время «18:00» — сегодня, а если прошло, то завтра
    if has_time:
        result = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if result <= now:
            result += timedelta(days=1)
        return result, work.strip(" ,.;")

    # 6. «конец дня» / «конец недели»
    if re.search(r"конец\s+дня", work):
        return now.replace(hour=18, minute=0, second=0, microsecond=0).replace(
            day=now.day), work
    if re.search(r"конец\s+недели", work):
        days_to_friday = (4 - now.weekday()) % 7
        target = now + timedelta(days=days_to_friday)
        return target.replace(hour=18, minute=0, second=0, microsecond=0), work

    return None, text


def extract_deadline(text: str, now: datetime, default_hour: int = 18):
    """Вынимает из текста хвост «до …». Возвращает (текст без срока, datetime|None)."""
    match = re.search(r"(?:^|\s)(?:до|к)\s+(?P<when>.+)$", text, re.IGNORECASE)
    if not match:
        return text.strip(), None
    candidate = match.group("when").strip()
    when, rest = parse_when(candidate, now, default_hour=default_hour)
    if when is None or rest:
        return text.strip(), None
    cleaned = (text[: match.start()]).strip(" ,.;")
    return cleaned, when


def human_when(moment: datetime, now: datetime) -> str:
    delta = moment - now
    days = delta.days
    if moment.date() == now.date():
        prefix = "сегодня"
    elif moment.date() == (now + timedelta(days=1)).date():
        prefix = "завтра"
    else:
        prefix = moment.strftime("%d.%m.%Y")
    text = f"{prefix} {moment.strftime('%H:%M')}"
    if delta.total_seconds() < -60:
        return text + " (просрочено)"
    if days >= 2:
        text += f" (через {days} дн.)"
    elif delta.total_seconds() >= 0:
        hours = int(delta.total_seconds() // 3600)
        if hours >= 1 and days < 1:
            text += f" (через {hours} ч)"
    return text
