#!/usr/bin/env python3
"""Поиск ЛПР: на сайтах компаний ищем адреса снабжения/механиков/руководителей."""
from __future__ import annotations

import csv
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path("<PROJECT_DIR>/ ")
CSV = ROOT / "Продажи" / "ЦЕЛИ-СТРОЙ.csv"
OUT = ROOT / "Продажи" / "ЛПР.csv"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/124 Safari/537.36"
MAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
BAD = re.compile(r"(\.png|\.jpg|example|sentry|wixpress|@2x|bitrix|noreply|no-reply)", re.I)
LPR = re.compile(r"^(snab|zakup|zak|mech|meh|teh|tex|logist|supply|director|dir|boss|office|b2b|prorab|proizvod|obekt)", re.I)
PATHS = ["/contacts", "/kontakty", "/contact", "/about", "/o-kompanii", ""]


def get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read(400_000).decode("utf-8", "ignore")


def emails_of(site: str) -> list[str]:
    if not site.startswith("http"):
        site = "http://" + site
    base = site.rstrip("/")
    found = set()
    for p in PATHS:
        try:
            html = get(base + p)
        except Exception:
            continue
        for m in MAIL.findall(html):
            m = m.lower()
            if BAD.search(m):
                continue
            found.add(m)
    return sorted(found)


def main() -> None:
    rows = [r for r in csv.DictReader(open(CSV, encoding="utf-8")) if r["site"] and r["segment"].startswith("A")]
    print("компаний tier A:", len(rows))
    out = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        fut = {pool.submit(emails_of, r["site"]): r for r in rows}
        for f in as_completed(fut):
            r = fut[f]
            try:
                mails = f.result()
            except Exception:
                continue
            lpr = [m for m in mails if LPR.match(m.split("@")[0])]
            if lpr:
                out.append({"company": r["company"], "site": r["site"], "email": lpr[0],
                            "all_emails": ";".join(mails[:6])})
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["company", "site", "email", "all_emails"])
        w.writeheader()
        w.writerows(out)
    print("нашли ЛПР-адресов:", len(out))


if __name__ == "__main__":
    main()
