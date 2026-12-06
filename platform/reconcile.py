"""Сверка с поставщиком: сопоставление наших данных и акта контрагента.

Чистая логика без БД: на входе два списка документов, на выходе расхождения.
Такой модуль можно вызывать из платформы и из бота, и он легко тестируется.
"""
from __future__ import annotations

from typing import Any

TOLERANCE = 0.01


def _index(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row.get("number") or row.get("документ") or "").strip()
        if not key:
            continue
        result[key] = {
            "number": key,
            "date": str(row.get("date") or ""),
            "amount": round(float(row.get("amount") or 0), 2),
            "kind": str(row.get("kind") or "upd"),
        }
    return result


def reconcile(ours: list[dict[str, Any]], theirs: list[dict[str, Any]]) -> dict[str, Any]:
    """Сверяет документы «наши» и «контрагента» и считает сальдо.

    Возвращает расхождения четырёх видов:
      · amount — сумма расходится;
      · only_ours — документ есть у нас, у контрагента нет;
      · only_theirs — документ есть у контрагента, у нас нет;
      · date — дата расходится (информационно).
    """
    left = _index(ours)
    right = _index(theirs)
    diffs: list[dict[str, Any]] = []

    for number in sorted(set(left) & set(right)):
        a, b = left[number], right[number]
        if abs(a["amount"] - b["amount"]) > TOLERANCE:
            diffs.append({
                "kind": "amount", "number": number,
                "ours": a["amount"], "theirs": b["amount"],
                "delta": round(a["amount"] - b["amount"], 2),
            })
        elif a["date"] and b["date"] and a["date"] != b["date"]:
            diffs.append({"kind": "date", "number": number, "ours": a["date"], "theirs": b["date"],
                          "delta": 0.0})

    for number in sorted(set(left) - set(right)):
        diffs.append({"kind": "only_ours", "number": number, "ours": left[number]["amount"],
                      "theirs": 0.0, "delta": left[number]["amount"]})
    for number in sorted(set(right) - set(left)):
        diffs.append({"kind": "only_theirs", "number": number, "ours": 0.0,
                      "theirs": right[number]["amount"], "delta": -right[number]["amount"]})

    our_total = round(sum(x["amount"] for x in left.values()), 2)
    their_total = round(sum(x["amount"] for x in right.values()), 2)
    blocking = [d for d in diffs if d["kind"] != "date"]
    return {
        "diffs": diffs,
        "blocking": blocking,
        "our_total": our_total,
        "their_total": their_total,
        "balance_delta": round(our_total - their_total, 2),
        "status": "ok" if not blocking else "discrepancy",
        "letter_needed": bool(blocking),
    }


def letter(rows: list[dict[str, Any]], counterparty: str, period: str) -> str:
    """Текст письма контрагенту по расхождениям (черновик)."""
    lines = [f"Добрый день!", "",
             f"По акту сверки за {period} по {counterparty} у нас есть расхождения:", ""]
    for item in rows:
        number = item["number"]
        if item["kind"] == "amount":
            lines.append(f"· документ {number}: у нас {item['ours']:.2f} ₽, у вас {item['theirs']:.2f} ₽ "
                         f"(разница {item['delta']:.2f} ₽)")
        elif item["kind"] == "only_ours":
            lines.append(f"· документ {number}: есть у нас на {item['ours']:.2f} ₽, в вашем акте нет")
        elif item["kind"] == "only_theirs":
            lines.append(f"· документ {number}: есть в вашем акте на {item['theirs']:.2f} ₽, у нас нет")
    lines += ["", "Просим уточнить и прислать исправленный акт.", "", "С уважением, ООО «РЕЗУЛЬТАТ»"]
    return "\n".join(lines)
