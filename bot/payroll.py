"""Зарплатные выплаты: сроки и суммы из дашборда."""
from __future__ import annotations

import json
import os
from datetime import datetime


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    return None


def upcoming(path: str, today: datetime) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    payroll = data.get("payroll") or {}
    items = []
    for kind, title, date_key, amount_key in (
        ("advance", "Аванс зарплаты", "advance_date", "advance"),
        ("final", "Зарплата за месяц", "final_date", "final"),
    ):
        moment = _parse(payroll.get(date_key))
        amount = payroll.get(amount_key)
        if not moment or amount is None:
            continue
        items.append({
            "kind": kind,
            "title": title,
            "date": moment,
            "amount": float(amount),
            "days_left": (moment.date() - today.date()).days,
            "period": f"{kind}:{moment:%Y-%m-%d}",
        })
    return items


def read(root: str, today: datetime) -> list[dict]:
    return upcoming(os.path.join(root, "Дашборд", "data", "finance.json"), today)
