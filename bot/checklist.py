"""Долги по чек-листу из дашборда (actions)."""
from __future__ import annotations

import json
import os

PRIORITY = {"P0": "🔴", "P1": "🟡", "P2": "⚪"}


def read(root: str) -> list[dict]:
    try:
        with open(os.path.join(root, "Дашборд", "data", "finance.json"), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    return data.get("actions") or []


def build_text(items: list[dict], money, today) -> str:
    if not items:
        return "📋 <b>Долги по чек-листу</b>\n\nНезакрытых пунктов нет."
    counts = {key: sum(1 for item in items if item.get("priority") == key) for key in PRIORITY}
    summary = " · ".join(f"{key}: {value}" for key, value in counts.items() if value)
    lines = [f"📋 <b>Долги по чек-листу</b>",
             f"На {today:%d.%m.%Y} · пунктов: {len(items)}" + (f" ({summary})" if summary else "")]
    order = {"P0": 0, "P1": 1, "P2": 2}
    for index, item in enumerate(sorted(items, key=lambda x: order.get(x.get("priority"), 9)), 1):
        emoji = PRIORITY.get(item.get("priority"), "•")
        title = item.get("title") or "Без названия"
        amount = item.get("amount")
        money_text = f" · {money(amount)}" if amount else ""
        deadline = item.get("deadline")
        deadline_text = f" · {deadline}" if deadline else ""
        lines.append(f"\n{index}. {emoji} <b>{title}</b>{money_text}{deadline_text}")
        detail = (item.get("detail") or "").strip()
        if detail:
            lines.append(f"   <i>{detail[:220]}</i>")
    lines.append("\n<i>Источник: Дашборд/data/finance.json</i>")
    return "\n".join(lines)
