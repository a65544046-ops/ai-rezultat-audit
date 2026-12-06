"""Сводка по реализации из дашборда finance.json."""
from __future__ import annotations

import json
import os
import re


def summary(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None

    revenue = data.get("revenue") or {}
    months = []
    count = 0
    gross = 0.0
    for item in revenue.get("monthly") or []:
        match = re.search(r"(\d+)\s*УПД", item.get("note") or "", re.I)
        if not match:
            continue
        number = int(match.group(1))
        amount = float(item.get("gross") or 0)
        count += number
        gross += amount
        months.append({"label": item.get("short") or item.get("month"), "count": number,
                       "gross": amount})

    receipts = float(revenue.get("receipts") or 0)
    ar_total = float(revenue.get("ar_total") or 0)
    collected = data.get("headline", {}).get("ar_collected_pct", 0)
    meta = data.get("meta") or {}
    return {
        "count": count,
        "gross": gross,
        "months": months,
        "receipts": receipts,
        "ar_total": ar_total,
        "collected_pct": collected,
        "paid_count": 0 if receipts <= 0 else None,
        "as_of": meta.get("as_of_label") or meta.get("as_of") or "—",
        "period": meta.get("period") or "—",
    }


def build_text(info: dict, money) -> str:
    lines = [
        "📦 <b>Реализация · с начала года</b>",
        f"Данные: {info['as_of']}",
        "",
        f"Проведено УПД: <b>{info['count']}</b> · <b>{money(info['gross'])}</b> с НДС",
    ]
    if info["paid_count"] is not None:
        lines.append(f"Оплачено: <b>{info['paid_count']} из {info['count']}</b> · "
                     f"{money(info['receipts'])}")
    else:
        lines.append(f"Оплачено: {money(info['receipts'])} "
                     f"({info['collected_pct']}% выручки); разбивка по УПД — по акту сверки")
    lines.append(f"Дебиторка: {money(info['ar_total'])} · оплачено {info['collected_pct']}%")
    if info["months"]:
        parts = [f"{item['label']} {item['count']}" for item in info["months"]]
        lines.append("По месяцам: " + " · ".join(parts))
    lines.append("")
    lines.append("<i>Источник: Дашборд/data/finance.json · обновление по понедельникам 09:00</i>")
    return "\n".join(lines)


def read(root: str) -> dict | None:
    return summary(os.path.join(root, "Дашборд", "data", "finance.json"))
