#!/usr/bin/env python3
"""Клиент REST API Битрикс24 (входящий вебхук) — только стандартная библиотека.

Токен не хранится в коде и не передаётся аргументами. Источники по порядку:
  1. переменная окружения B24_WEBHOOK;
  2. строка `B24_WEBHOOK=...` в файле секретов проекта бухгалтерии
     (~/Documents/Бухгалтерия/ООО Результат/docs/02-ДОСТУПЫ-И-СЕКРЕТЫ.md),
     путь можно переопределить через B24_SECRETS_FILE.

Использование:
  python3 tools/bitrix24.py profile
  python3 tools/bitrix24.py check
  python3 tools/bitrix24.py tasks --limit 100 [--json]
  python3 tools/bitrix24.py deals --since 2026-01-01
  python3 tools/bitrix24.py export --out Работа/битрикс24 --entities deals,leads,contacts,companies,tasks [--all]

Ограничения API: ~2 запроса в секунду, страницы по 50 записей, параметры
массива передаются как select[]=... (плоско, без вложенности).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_SECRETS = Path.home() / "Documents/Бухгалтерия/ООО Результат/docs/02-ДОСТУПЫ-И-СЕКРЕТЫ.md"
WEBHOOK_RE = re.compile(r"https://[A-Za-z0-9.-]+/rest/\d+/[A-Za-z0-9]+/?")
PAGE = 50
SLEEP = 0.55          # ~2 запроса в секунду
RETRIES = 4


# --------------------------------------------------------------------------- #
# Токен

def load_webhook() -> str:
    env = os.environ.get("B24_WEBHOOK", "").strip()
    if env:
        return env.rstrip("/") + "/"

    path = Path(os.environ.get("B24_SECRETS_FILE", DEFAULT_SECRETS)).expanduser()
    if not path.exists():
        raise SystemExit(
            f"Не найден файл секретов: {path}\n"
            "Задайте B24_WEBHOOK или B24_SECRETS_FILE."
        )
    text = path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        if "B24_WEBHOOK" in line:
            m = WEBHOOK_RE.search(line)
            if m:
                return m.group(0).rstrip("/") + "/"
    m = WEBHOOK_RE.search(text)
    if m:
        return m.group(0).rstrip("/") + "/"
    raise SystemExit(f"В {path} не найдена ссылка вебхука (https://<портал>/rest/<id>/<код>/).")


# --------------------------------------------------------------------------- #
# HTTP

def call(webhook: str, method: str, params=None):
    """Один вызов REST. params — список пар (ключ, значение), ключи в форме select[]."""
    pairs = list(params or [])
    body = urllib.parse.urlencode(pairs, doseq=True).encode()
    url = webhook + method + ".json"
    last = None
    for attempt in range(RETRIES):
        try:
            req = urllib.request.Request(
                url, data=body,
                headers={"User-Agent": "DSH-bitrix24/1.0", "Accept": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=60) as r:
                payload = json.loads(r.read().decode("utf-8", "replace"))
            if "error" in payload:
                raise RuntimeError(f"{method}: {payload['error']} — {payload.get('error_description', '')}")
            return payload
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read()[:300]!r}"
            if e.code in (429, 503):
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(f"{method}: {last}")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = repr(e)
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"{method}: не удалось выполнить запрос ({last})")


def fetch(webhook: str, method: str, params=None, limit=None, key="result"):
    """Постраничная выборка. limit=None — забрать всё."""
    out, start = [], 0
    while True:
        page = call(webhook, method, list(params or []) + [("start", start)])
        chunk = page.get(key)
        if chunk is None and key != "result":
            chunk = page.get("result")
        chunk = chunk or []
        if isinstance(chunk, dict):
            chunk = next((v for v in chunk.values() if isinstance(v, list)), [])
        out.extend(chunk)
        if limit and len(out) >= limit:
            return out[:limit]
        if "next" not in page or not page["next"] or not chunk:
            return out
        start = page["next"]
        time.sleep(SLEEP)


# --------------------------------------------------------------------------- #
# Сущности

def q(**kw):
    """{'select': ['ID','TITLE']} -> [('select[]','ID'), ('select[]','TITLE')]"""
    pairs = []
    for k, v in kw.items():
        if v is None:
            continue
        if isinstance(v, dict):                     # filter={...}, order={...}
            for sub, val in v.items():
                pairs.append((f"{k}[{sub}]", val))
        elif isinstance(v, (list, tuple)):
            for item in v:
                pairs.append((f"{k}[]", item))
        else:
            pairs.append((k, v))
    return pairs


CRM = {
    "deals":    ("crm.deal.list",    "TITLE",    "DATE_CREATE"),
    "leads":    ("crm.lead.list",    "TITLE",    "DATE_CREATE"),
    "contacts": ("crm.contact.list", "NAME",     "DATE_CREATE"),
    "companies":("crm.company.list","TITLE",    "DATE_CREATE"),
}

DEAL_FIELDS = ["ID", "TITLE", "STAGE_ID", "OPPORTUNITY", "CURRENCY_ID", "ASSIGNED_BY_ID",
               "DATE_CREATE", "DATE_MODIFY", "CLOSEDATE", "CLOSED", "CATEGORY_ID", "CONTACT_ID"]
LEAD_FIELDS = ["ID", "TITLE", "STATUS_ID", "OPPORTUNITY", "CURRENCY_ID", "ASSIGNED_BY_ID",
               "DATE_CREATE", "DATE_MODIFY", "SOURCE_ID"]
CONTACT_FIELDS = ["ID", "NAME", "LAST_NAME", "SECOND_NAME", "PHONE", "EMAIL", "ASSIGNED_BY_ID",
                  "DATE_CREATE", "DATE_MODIFY", "COMPANY_ID"]
COMPANY_FIELDS = ["ID", "TITLE", "PHONE", "EMAIL", "ASSIGNED_BY_ID", "DATE_CREATE", "INN", "KPP",
                  "ADDRESS", "EMPLOYEES"]
TASK_FIELDS = ["id", "title", "status", "responsibleId", "createdBy", "created", "deadline",
               "closedDate", "groupId", "priority", "accomplices"]


def crm_rows(webhook, key, fields, limit=None, since=None, until=None):
    method = CRM[key][0]
    params = q(select=fields, order={"DATE_CREATE": "ASC"})
    flt = {}
    if since:
        flt[">=DATE_CREATE"] = since
    if until:
        flt["<=DATE_CREATE"] = until
    if flt:
        params += q(filter=flt)
    return fetch(webhook, method, params, limit=limit)


def task_rows(webhook, limit=None, since=None, until=None):
    params = q(select=TASK_FIELDS, order={"ID": "DESC"})
    flt = {}
    if since:
        flt[">=CREATED"] = since
    if until:
        flt["<=CREATED"] = until
    if flt:
        params += q(filter=flt)
    raw = fetch(webhook, "tasks.task.list", params, limit=limit)
    return [t.get("result", t) if isinstance(t, dict) else t for t in raw]


def call_stats(webhook, since, until):
    params = q(FILTER={">=CALL_START_DATE": since, "<=CALL_START_DATE": until})
    return fetch(webhook, "voximplant.statistic.get", params)


def activities(webhook, type_id, since=None, until=None, limit=None):
    """TYPE_ID: 2 — звонок, 4 — письмо, 1 — встреча, 6 — задача."""
    flt = {"TYPE_ID": type_id}
    if since:
        flt[">=CREATED"] = since
    if until:
        flt["<=CREATED"] = until
    params = q(select=["ID", "TYPE_ID", "SUBJECT", "OWNER_ID", "OWNER_TYPE_ID",
                       "RESPONSIBLE_ID", "CREATED", "START_TIME", "END_TIME", "DIRECTION", "COMPLETED"],
               filter=flt, order={"ID": "DESC"})
    return fetch(webhook, "crm.activity.list", params, limit=limit)


def disk_tree(webhook, max_depth=1, max_items=200):
    out = []
    for st in call(webhook, "disk.storage.getlist").get("result", []):
        out.append({"kind": "storage", "id": st["ID"], "name": st["NAME"], "depth": 0})
        if max_depth >= 1:
            try:
                kids = call(webhook, "disk.folder.getchildren", q(id=st["ROOT_OBJECT_ID"], limit=50))
            except RuntimeError as e:
                out.append({"kind": "error", "name": str(e)[:120]})
                continue
            for f in (kids.get("result") or [])[:max_items]:
                out.append({"kind": f.get("TYPE"), "id": f.get("ID"), "name": f.get("NAME"),
                            "depth": 1, "size": (f.get("SIZE") or 0),
                            "created": f.get("CREATE_TIME"), "storage": st["NAME"]})
    return out


# --------------------------------------------------------------------------- #
# Вывод

def to_csv(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return 0
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
                        for k, v in r.items()})
    return len(rows)


def print_table(rows, cols, limit=10):
    for r in rows[:limit]:
        print(" | ".join(str(r.get(c, ""))[:40] for c in cols))
    if len(rows) > limit:
        print(f"... всего {len(rows)}")


# --------------------------------------------------------------------------- #
# Команды

def cmd_profile(wh, a):
    p = call(wh, "profile")["result"]
    print(f"Портал: {urllib.parse.urlparse(wh).netloc}")
    print(f"Пользователь: {p.get('NAME')} {p.get('LAST_NAME')} (ID {p.get('ID')}), "
          f"админ: {p.get('ADMIN')}, часовой пояс: {p.get('TIME_ZONE')}")
    print("Связь есть, вебхук действителен.")


def cmd_check(wh, a):
    rows = []
    for key in CRM:
        try:
            r = call(wh, CRM[key][0], q(select=["ID"], count=1))
            total = r.get("total")
            rows.append({"сущность": key, "записей": total, "статус": "ok"})
        except RuntimeError as e:
            rows.append({"сущность": key, "записей": "-", "статус": str(e)[:60]})
    probes = [
        ("tasks", "tasks.task.list", q(select=["id"])),
        ("calls", "voximplant.statistic.get", q(FILTER={">=CALL_START_DATE": a.since or "2026-01-01"})),
        ("mail (активности CRM)", "crm.activity.list", q(filter={"TYPE_ID": 4}, select=["ID"])),
        ("disk", "disk.storage.getlist", []),
        ("users", "user.get", q(select=["ID"])),
        ("calendar", "calendar.event.get", q(type="user", ownerId=44)),
        ("док-генератор", "documentgenerator.template.list", []),
    ]
    for name, method, params in probes:
        try:
            r = call(wh, method, params)
            res = r.get("result")
            if isinstance(res, list):
                n = len(res)
            elif isinstance(res, dict):
                inner = next((v for v in res.values() if isinstance(v, list)), None)
                n = res.get("total") or (len(inner) if isinstance(inner, list) else "ok")
            else:
                n = "ok"
            if r.get("next"):
                n = f"{n}+"
            rows.append({"сущность": name, "записей": n, "статус": "ok"})
        except RuntimeError as e:
            rows.append({"сущность": name, "записей": "-", "статус": str(e)[:60]})
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    w = max(len(r["сущность"]) for r in rows)
    for r in rows:
        print(f"{r['сущность']:<{w}}  {str(r['записей']):>7}  {r['статус']}")


def _crm_cmd(wh, a, key):
    rows = crm_rows(wh, key, {"deals": DEAL_FIELDS, "leads": LEAD_FIELDS,
                              "contacts": CONTACT_FIELDS, "companies": COMPANY_FIELDS}[key],
                    limit=None if a.all else a.limit, since=a.since, until=a.until)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    cols = {"deals": ["ID", "TITLE", "STAGE_ID", "OPPORTUNITY", "DATE_CREATE"],
            "leads": ["ID", "TITLE", "STATUS_ID", "OPPORTUNITY", "DATE_CREATE"],
            "contacts": ["ID", "LAST_NAME", "NAME", "DATE_CREATE"],
            "companies": ["ID", "TITLE", "INN", "DATE_CREATE"]}[key]
    print_table(rows, cols, a.limit)


def cmd_tasks(wh, a):
    rows = task_rows(wh, limit=None if a.all else a.limit, since=a.since, until=a.until)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    print_table(rows, ["id", "title", "status", "responsibleId", "created", "deadline"], a.limit)


def cmd_calls(wh, a):
    rows = call_stats(wh, a.since or "2026-01-01", a.until or "2026-12-31")
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    print_table(rows, ["ID", "CALL_START_DATE", "PHONE_NUMBER", "CALL_TYPE", "CALL_DURATION"], a.limit)


def cmd_mail(wh, a):
    rows = activities(wh, 4, a.since, a.until, None if a.all else a.limit)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    print_table(rows, ["ID", "SUBJECT", "OWNER_TYPE_ID", "OWNER_ID", "CREATED"], a.limit)


def cmd_disk(wh, a):
    rows = disk_tree(wh, max_depth=a.depth, max_items=a.limit)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    for r in rows[:a.limit]:
        print(f"{'  ' * r.get('depth', 0)}{r.get('kind')}: {r.get('name')} ({r.get('id', '')})")


def cmd_export(wh, a):
    out = Path(a.out).expanduser()
    if not out.is_absolute():
        out = Path.cwd() / out
    out.mkdir(parents=True, exist_ok=True)
    ents = [e.strip() for e in a.entities.split(",") if e.strip()]
    summary = []
    for ent in ents:
        t0 = time.time()
        if ent in CRM:
            fields = {"deals": DEAL_FIELDS, "leads": LEAD_FIELDS,
                      "contacts": CONTACT_FIELDS, "companies": COMPANY_FIELDS}[ent]
            rows = crm_rows(wh, ent, fields, limit=None if a.all else a.limit,
                            since=a.since, until=a.until)
        elif ent == "tasks":
            rows = task_rows(wh, limit=None if a.all else a.limit, since=a.since, until=a.until)
        elif ent == "calls":
            rows = call_stats(wh, a.since or "2026-01-01", a.until or "2026-12-31")
        elif ent == "mail":
            rows = activities(wh, 4, a.since, a.until, None if a.all else a.limit)
        elif ent == "disk":
            rows = disk_tree(wh, max_depth=a.depth, max_items=a.limit)
        else:
            print(f"пропуск: неизвестная сущность {ent}", file=sys.stderr)
            continue
        n = to_csv(out / f"{ent}.csv", rows)
        (out / f"{ent}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        summary.append({"сущность": ent, "строк": n, "сек": round(time.time() - t0, 1)})
        print(f"{ent}: {n} строк, {round(time.time() - t0, 1)} c", file=sys.stderr)
    (out / "summary.json").write_text(json.dumps({"экспорт": time.strftime("%Y-%m-%d %H:%M:%S"),
                                                  "сущности": summary}, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def main():
    ap = argparse.ArgumentParser(description="Битрикс24 REST API через входящий вебхук")
    ap.add_argument("--json", action="store_true", help="вывод в JSON")
    ap.add_argument("--limit", type=int, default=10, help="сколько строк вывести/выгрузить")
    ap.add_argument("--all", action="store_true", help="забрать всё (без ограничения строк)")
    ap.add_argument("--since", help="с даты YYYY-MM-DD")
    ap.add_argument("--until", help="по дату YYYY-MM-DD")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("profile", "check", "tasks", "deals", "leads", "contacts",
                 "companies", "calls", "mail", "disk", "export"):
        p = sub.add_parser(name)
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        p.add_argument("--limit", type=int, default=argparse.SUPPRESS)
        p.add_argument("--all", action="store_true", default=argparse.SUPPRESS)
        p.add_argument("--since", default=argparse.SUPPRESS)
        p.add_argument("--until", default=argparse.SUPPRESS)
        if name == "export":
            p.add_argument("--out", default="Работа/битрикс24")
            p.add_argument("--entities", default="deals,leads,contacts,companies,tasks")
        if name == "disk":
            p.add_argument("--depth", type=int, default=1)
    a = ap.parse_args()
    for attr, default in (("json", False), ("limit", 10), ("all", False),
                          ("since", None), ("until", None), ("depth", 1),
                          ("out", "Работа/битрикс24"),
                          ("entities", "deals,leads,contacts,companies,tasks")):
        if not hasattr(a, attr):
            setattr(a, attr, default)
    wh = load_webhook()
    {"profile": cmd_profile, "check": cmd_check, "tasks": cmd_tasks,
     "deals": lambda w, x: _crm_cmd(w, x, "deals"),
     "leads": lambda w, x: _crm_cmd(w, x, "leads"),
     "contacts": lambda w, x: _crm_cmd(w, x, "contacts"),
     "companies": lambda w, x: _crm_cmd(w, x, "companies"),
     "calls": cmd_calls, "mail": cmd_mail, "disk": cmd_disk,
     "export": cmd_export}[a.cmd](wh, a)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        sys.exit(0)
