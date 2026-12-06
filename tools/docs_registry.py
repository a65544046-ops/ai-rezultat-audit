#!/usr/bin/env python3
"""Реестр документов фирмы: сканирует проект, считает хеши, находит дубли.

Использование:
  python3 tools/docs_registry.py            — анализ и отчёт
  python3 tools/docs_registry.py --json     — машинный вывод
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOC_EXT = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".jpg", ".jpeg", ".png",
           ".webp", ".txt", ".xml", ".csv", ".zip"}
SKIP_DIRS = {"Сессии", "__pycache__", "node_modules", ".git", "Архив", "неактуальные",
             "УСТАРЕЛ", "backup-", ".venv"}
SKIP_ROOTS = {"Дашборд", "ТГ-бот", "Промты", "Документы-фирмы"}
# Документы-фирмы — зеркало Google Диска: копии здесь не являются «дублями»
# (это осознанное дублирование оригиналов, см. Документы-фирмы/РЕЕСТР.md).

# Тип документа по имени файла
TYPE_RULES = [
    ("платёжное поручение", r"плат[её]ж|поручен|ПЛАТЕЖ|payment"),
    ("декларация", r"декларац|NO_NDS|NO_PRIB|РСВ|6-НДФЛ|ЕФС|УИС|уведомлен"),
    ("квитанция", r"квитанц|подтвержд|docflow|чек"),
    ("счёт-фактура/УПД", r"\bУПД\b|\bСФ\b|сч[её]т-фактур|упд"),
    ("счёт на оплату", r"сч[её]т[_ -]?на[_ -]?оплат|Сч[её]т-\d|invoice"),
    ("договор", r"договор|контракт"),
    ("акт", r"\bакт\b|ОС-1|М-\d|ЭСМ"),
    ("кадры", r"приказ|Т-1|ТД|трудов|паспорт|патент|заявлен|СНИЛС|согласи"),
    ("техника", r"ПСМ|ЭПСМ|ПТС|лизинг|Европлан"),
    ("путевой лист", r"путев|ПЛ[-_]"),
    ("банк", r"выписк|реестр|банк"),
]


def doc_type(name: str) -> str:
    low = name.lower()
    for label, rx in TYPE_RULES:
        if re.search(rx, low):
            return label
    return "прочее"


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def scan() -> list[dict]:
    items = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        rel = os.path.relpath(dirpath, ROOT)
        if any(rel.startswith(s) for s in SKIP_ROOTS):
            continue
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS and not d.startswith("backup-")]
        for fn in filenames:
            ext = os.path.splitext(fn)[1].lower()
            if ext not in DOC_EXT:
                continue
            path = os.path.join(dirpath, fn)
            try:
                st = os.stat(path)
                items.append({
                    "path": os.path.relpath(path, ROOT),
                    "name": fn,
                    "type": doc_type(fn),
                    "size": st.st_size,
                    "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    "sha256": sha256(path),
                })
            except OSError:
                continue
    return items


def main() -> None:
    items = scan()
    by_hash: dict[str, list[dict]] = {}
    for it in items:
        by_hash.setdefault(it["sha256"], []).append(it)

    dups = {h: v for h, v in by_hash.items() if len(v) > 1}
    stale = [it for it in items if re.search(r"УСТАРЕЛ|неактуальн|старая|\bold\b", it["path"], re.I)]

    if "--json" in sys.argv:
        print(json.dumps({"total": len(items), "duplicates": dups, "stale": stale},
                         ensure_ascii=False, indent=1))
        return

    total_mb = sum(i["size"] for i in items) / 1048576
    dup_waste = sum(v[0]["size"] * (len(v) - 1) for v in dups.values()) / 1048576
    print(f"Документов: {len(items)} · {total_mb:.1f} МБ")
    print(f"Групп дублей: {len(dups)} · лишнего места: {dup_waste:.1f} МБ")
    print(f"Устаревших версий: {len(stale)}")
    print()
    for h, files in sorted(dups.items(), key=lambda x: -x[1][0]["size"])[:15]:
        print(f"  ДУБЛЬ {files[0]['size']//1024} КБ · {files[0]['type']}")
        for f in files:
            print(f"    - {f['path']}")
    print()
    print("Устаревшие (перенести в Архив/УСТАРЕЛ):")
    for it in stale[:15]:
        print(f"  - {it['path']}")


if __name__ == "__main__":
    main()
