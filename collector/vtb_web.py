#!/usr/bin/env python3
"""Остаток ВТБ из открытой сессии «ВТБ Бизнес» (Chromium-Gost, CDP 9333).

Только чтение. Ничего не подписывает и не отправляет.
Если сессия истекла (страница логина/СМС) — пишет статус need_auth и выходит с кодом 1.
Обновляет data/live/cash_actual.json (сохраняя Альфу) и data/live/vtb_status.json.

Запуск:
    python3 collector/vtb_web.py
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

os.environ.setdefault("CDP_PORT", "9333")
ROOT = Path(__file__).resolve().parents[1]          # .../Дашборд
sys.path.insert(0, str(ROOT.parent / "tools"))
import cdp  # noqa: E402

LIVE = ROOT / "data" / "live"
CASH = LIVE / "cash_actual.json"
STATUS = LIVE / "vtb_status.json"
URL = "https://db.vtb.ru/dashboard/history/semitransactions/all"


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def open_tab() -> dict:
    req = urllib.request.Request(
        "http://127.0.0.1:9333/json/new?" + urllib.parse.quote(URL, safe=":/?#=&%"),
        method="PUT",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def find_target() -> dict:
    for t in cdp.http_json("/json/list"):
        if t.get("type") == "page" and "db.vtb.ru" in (t.get("url") or ""):
            return t
    return open_tab()


def parse_balance(text: str) -> float | None:
    # «Доступный остаток … на рублёвых счетах … 22 000,00₽»
    m = re.search(r"Доступный остаток[\s\S]{0,160}?([\d\s]{1,18},\d{2})\s*₽", text)
    if not m:
        return None
    return float(m.group(1).replace(" ", "").replace("\u00a0", "").replace(",", "."))


def main() -> int:
    try:
        t = find_target()
    except Exception as exc:  # noqa: BLE001
        STATUS.write_text(json.dumps({"checked_at": now(), "status": "cdp_unavailable",
                                      "error": str(exc)[:300]}, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
        print("CDP 9333 недоступен:", exc)
        return 1
    ws = cdp.WS(t["webSocketDebuggerUrl"])
    try:
        ws.call("Page.bringToFront", timeout=10)
        if "db.vtb.ru" not in (t.get("url") or ""):
            ws.call("Page.navigate", {"url": URL}, timeout=15)
            time.sleep(6)
        text = cdp.evaluate(ws, "document.body.innerText") or ""
        balance = parse_balance(text)
        if balance is None:
            # не на дашборде (например, страница выписок) — открываем дашборд
            ws.call("Page.navigate", {"url": URL}, timeout=15)
            time.sleep(6)
            text = cdp.evaluate(ws, "document.body.innerText") or ""
            balance = parse_balance(text)
        if balance is None:
            if "Введите код из СМС" in text or "Неверное имя пользователя" in text:
                STATUS.write_text(json.dumps({"checked_at": now(), "status": "need_auth",
                                              "error": "сессия ВТБ истекла — нужен вход по СМС"},
                                             ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                print("ВТБ: сессия истекла, нужен вход")
                return 1
            STATUS.write_text(json.dumps({"checked_at": now(), "status": "parse_error",
                                          "error": "не найден «Доступный остаток»",
                                          "preview": text[:500]}, ensure_ascii=False, indent=2) + "\n",
                              encoding="utf-8")
            print("ВТБ: не найден остаток")
            return 1
        old = json.loads(CASH.read_text(encoding="utf-8")) if CASH.exists() else {}
        alfa = float(old.get("alfa") or 0)
        alfa_as_of = old.get("alfa_as_of") or old.get("as_of")
        data = {
            "as_of": datetime.now().date().isoformat(),
            "alfa": alfa,
            "vtb": balance,
            "total": round(alfa + balance, 2),
            "alfa_as_of": alfa_as_of,
            "vtb_as_of": datetime.now().date().isoformat(),
            "source": "ВТБ Бизнес (личный кабинет) + Альфа-Банк (последняя выписка)",
            "note": "ВТБ обновлён автоматически из открытой сессии; только чтение",
        }
        CASH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        STATUS.write_text(json.dumps({"checked_at": now(), "status": "ok", "vtb": balance,
                                      "total": data["total"]}, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
        print(f"ВТБ: {balance:,.2f} ₽; итого {data['total']:,.2f} ₽".replace(",", " "))
        return 0
    finally:
        ws.close()


if __name__ == "__main__":
    raise SystemExit(main())
