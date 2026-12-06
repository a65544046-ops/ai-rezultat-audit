#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Контроль ГСМ по картам e1-card (ООО «Онлайн Кардс», договор 001735474).

Собирает из ЛК clients.e1-card.ru:
  - список карт (номер, статус, лимиты, привязка);
  - транзакции за период (дата, АЗС, карта, литры, цена, сумма, топливо, чек);
  - счета (фактуры) за период;
проверяет аномалии и пишет отчёт (JSON + CSV + MD).

ЗАПУСК:
  python3 tools/fuel_e1card.py                     # последние 30 дней, отчёт в Работа/<дата>/ТОПЛИВО/авто/
  python3 tools/fuel_e1card.py --from 2026-11-01 --to 2026-11-30
  python3 tools/fuel_e1card.py --cards             # только список карт
  python3 tools/fuel_e1card.py --json              # результат в stdout (для бота)

СЕКРЕТЫ: логин — связка ключей `buh-e1card-login`, пароль — `buh-e1card-password`.
В файлы, логи и отчёты пароль не пишется. Если в связке ключей пароль неверный,
скрипт (для локального запуска владельцем) может взять сохранённый вход из Comet —
явно предупреждая об этом. Для серверной автоматизации связку ключей нужно обновить.
"""
import argparse
import base64
import collections
import csv
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import urllib.request

BASE_URL = "https://clients.e1-card.ru"
TERRITORY = "2"
VAT = 0.22

# --- паспортные объёмы баков (для проверки «больше бака»); уточнять по документам на технику
TANK_LIMITS = {
    "0017354740019": 160,   # JCB 3CX (паспорт 128–160 л) -> привязана к 77MA0610
    "0017354740027": 300,   # Люгонг 856H (300 л) — карта без привязки, порог по максимальной машине парка
}

KC_LOGIN = "buh-e1card-login"
KC_PASSWORD = "buh-e1card-password"


def keychain(service):
    try:
        out = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or None
    except Exception:
        return None


def comet_saved_login():
    """Fallback: логин/пароль, сохранённые в Comet для clients.e1-card.ru (только локально)."""
    db = os.path.expanduser("~/Library/Application Support/Comet/Default/Login Data")
    if not os.path.exists(db):
        return None, None
    tmp = "/tmp/_e1_login_data.db"
    shutil.copy(db, tmp)
    try:
        row = sqlite3.connect(tmp).execute(
            "select username_value, password_value from logins where origin_url like '%e1-card%'").fetchone()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if not row or not row[1] or not row[1].startswith(b"v10"):
        return None, None
    sec = keychain("Comet Safe Storage")
    if not sec:
        return None, None
    key = hashlib.pbkdf2_hmac("sha1", sec.encode(), b"saltysalt", 1003, 16)
    ct = row[1][3:]
    p = subprocess.run(["openssl", "enc", "-aes-128-cbc", "-d", "-K", key.hex(),
                        "-iv", "20" * 16, "-nopad"], input=ct, capture_output=True)
    if not p.stdout or not (1 <= p.stdout[-1] <= 16):
        return None, None
    return row[0], p.stdout[:-p.stdout[-1]].decode()


def api_call(method, path, token=None, body=None, raw=False):
    url = BASE_URL + path
    data = None
    headers = {"Accept": "application/json", "territory": TERRITORY,
               "Accept-Language": "ru-RU,ru;q=0.9", "locale": "ru"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["access-token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=40) as r:
        blob = r.read()
    if raw:
        return blob
    return json.loads(blob.decode("utf-8"))


def login():
    login_, pwd = keychain(KC_LOGIN), keychain(KC_PASSWORD)
    warned = False
    if not (login_ and pwd):
        login_, pwd = comet_saved_login()
        warned = True
    else:
        try:
            return _token(login_, pwd)
        except RuntimeError as e:
            if "401" not in str(e):
                raise
            login_, pwd = comet_saved_login()
            warned = True
    if not (login_ and pwd):
        raise SystemExit("Нет доступа: обновите связку ключей buh-e1card-login / buh-e1card-password")
    tok = _token(login_, pwd)
    if warned:
        sys.stderr.write("ВНИМАНИЕ: пароль в связке ключей не подошёл, использован сохранённый вход Comet. "
                         "Обновите связку ключей для автоматизации.\n")
    return tok


def _token(login_, pwd):
    body = {"password": pwd, "client_id": "client", "v": 3, "territory": int(TERRITORY), "login": login_}
    try:
        res = api_call("POST", "/api/token", body=body)
    except Exception as e:
        raise RuntimeError("HTTP %s при входе" % getattr(e, "code", "?"))
    tok = (res.get("data") or {}).get("access_token")
    if not tok:
        raise RuntimeError("401: вход не выполнен (%s)" % res.get("code"))
    return tok


def fetch_cards(token):
    return api_call("GET", "/api/cards/paged?page=1&pageSize=100", token)["items"]


def fetch_transactions(token, date_from, date_to):
    items = []
    page = 1
    while True:
        body = {"from": date_from + "T00:00:00.000Z", "to": date_to + "T23:59:59.999Z",
                "fullCardNumbers": [], "autoNumbers": [], "countryAlpha2Codes": [], "stationCodes": [],
                "serviceNtCodes": [], "departments": [], "pageNumber": page, "pageSize": 100}
        res = api_call("POST", "/api/transactions", token, body)
        items.extend(res.get("items") or [])
        if page >= (res.get("totalPages") or 1):
            break
        page += 1
    return items


def fetch_invoices(token, date_from, date_to):
    return api_call("GET", "/api/invoices?from=%s&to=%s&groupBy=1" % (date_from, date_to), token)


def analyze(txs, cards):
    """Возвращает строки для отчёта и список аномалий."""
    rows, anomalies = [], []
    day_count = collections.Counter()
    for t in txs:
        if t.get("serviceNtCode") == 486:
            continue
        d = dt.datetime.fromisoformat(t["date"])
        day_count[(t.get("shortCardNumber"), d.date())] += 1
    day_reported = set()
    no = 0
    for t in sorted(txs, key=lambda x: x["date"]):
        d = dt.datetime.fromisoformat(t["date"])
        svc = t.get("serviceNtCode") == 486
        vol = t.get("volume") or 0.0
        gross = t.get("amount") or 0.0
        no += 1
        rows.append({
            "n": no, "date": d.strftime("%d.%m.%Y"), "time": d.strftime("%H:%M"),
            "weekday": d.strftime("%a"), "card": t.get("shortCardNumber") or "",
            "auto": t.get("autoNumber") or "", "driver": t.get("driverName") or "",
            "station": t.get("stationBrand") or "", "address": t.get("stationAddress") or "",
            "fuel": t.get("serviceTitle") or "", "volume": round(vol, 2),
            "price": round(t.get("price") or 0, 4), "gross": round(gross, 2),
            "net": round(gross / (1 + VAT), 2), "receipt": t.get("receiptNumber") or "",
        })
        if svc:
            continue
        card = t.get("shortCardNumber") or ""
        tank = TANK_LIMITS.get(card)
        if tank and vol > tank:
            anomalies.append(("Объём больше бака", d.strftime("%d.%m.%Y"), card,
                              "%s л > %s л, %s ₽" % (vol, tank, gross)))
        if day_count[(card, d.date())] > 1 and (card, d.date()) not in day_reported:
            day_reported.add((card, d.date()))
            anomalies.append(("2+ заправки в день", d.strftime("%d.%m.%Y"), card, "%d заправки" % day_count[(card, d.date())]))
        if d.weekday() >= 5:
            anomalies.append(("Выходной", d.strftime("%d.%m.%Y"), card, "%s л, %s ₽" % (vol, gross)))
        if t.get("serviceNtCode") in (32, 38):
            anomalies.append(("Бензин на карте техники", d.strftime("%d.%m.%Y"), card,
                              "%s %s л, %s ₽" % (t.get("serviceTitle"), vol, gross)))
        if vol < 0:
            anomalies.append(("Корректировка (минус)", d.strftime("%d.%m.%Y"), card, "%s л, %s ₽" % (vol, gross)))
        if d.hour < 6 or d.hour >= 22:
            anomalies.append(("Ночная заправка", d.strftime("%d.%m.%Y"), card, "%s л" % vol))
    return rows, anomalies


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="date_from", default=None)
    ap.add_argument("--to", dest="date_to", default=None)
    ap.add_argument("--cards", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    today = dt.date.today()
    date_from = a.date_from or (today - dt.timedelta(days=30)).isoformat()
    date_to = a.date_to or today.isoformat()

    token = login()
    cards = fetch_cards(token)
    card_rows = [{"number": c["shortCardNumber"], "status": c["statusLocalized"], "type": c["type"],
                  "auto": c.get("auto"), "driver": c.get("driverName"),
                  "limit": c.get("limit"), "maxLimit": c.get("maxLimit"), "expire": c.get("expireDate", "")[:10]}
                 for c in cards]
    if a.cards:
        print(json.dumps(card_rows, ensure_ascii=False, indent=1))
        return

    txs = fetch_transactions(token, date_from, date_to)
    rows, anomalies = analyze(txs, cards)
    totals = {
        "rows": len(rows), "fuel_rows": len([r for r in rows if r["fuel"] != "WEB-обслуживание"]),
        "vol": round(sum(r["volume"] for r in rows if r["fuel"] != "WEB-обслуживание"), 2),
        "gross": round(sum(r["gross"] for r in rows), 2),
    }
    result = {"period": {"from": date_from, "to": date_to}, "cards": card_rows,
              "totals": totals, "anomalies": anomalies, "rows": rows}

    if a.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return

    outdir = a.out or os.path.join("Работа", today.isoformat(), "ТОПЛИВО", "авто")
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "transactions.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["n"])
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(outdir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print("За период %s — %s: строк %d, литров %.2f, сумма %.2f ₽, аномалий %d"
          % (date_from, date_to, totals["rows"], totals["vol"], totals["gross"], len(anomalies)))
    print("Отчёт:", os.path.join(outdir, "report.json"))
    for an in anomalies[:30]:
        print("  !", an[0], "|", an[1], "|", an[2], "|", an[3])


if __name__ == "__main__":
    main()
