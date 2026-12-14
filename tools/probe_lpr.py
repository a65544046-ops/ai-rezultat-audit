#!/usr/bin/env python3
"""Проверка существования типовых ящиков ЛПР (snab@, zakup@, mech@…) через SMTP RCPT."""
from __future__ import annotations

import csv
import json
import os
import smtplib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path("<PROJECT_DIR>/ ")
CSV = ROOT / "Продажи" / "ЦЕЛИ-СТРОЙ.csv"
OUT = ROOT / "Продажи" / "ЛПР.csv"
CREDS = Path(os.path.expanduser("~/Documents/deepseek-harness/default-workspace/mail/.creds.json"))
FROM = json.loads(CREDS.read_text(encoding="utf-8"))["user"]
PREFIXES = ["snab", "zakupki", "zakup", "mech", "teh", "logist", "b2b", "director", "prorab", "obekt"]


def mx(domain: str) -> str:
    import subprocess
    out = subprocess.run(["dig", "+short", "MX", domain], capture_output=True, text=True, timeout=15).stdout
    hosts = [x.split()[-1].rstrip(".") for x in out.strip().splitlines() if x.strip()]
    return hosts[0] if hosts else ""


def probe(domain: str) -> list[str]:
    host = mx(domain)
    if not host:
        return []
    good = []
    try:
        with smtplib.SMTP(host, 25, timeout=15) as s:
            s.ehlo("rezultat.ru")
            # отсеиваем catch-all: если принимают несуществующий ящик — доверять нельзя
            s.mail(FROM)
            fake_code, _ = s.rcpt(f"zzqqxx-{domain.split('.')[0]}@{domain}")
            s.rset()
            if fake_code in (250, 251):
                return []
            for p in PREFIXES:
                addr = f"{p}@{domain}"
                try:
                    s.mail(FROM)
                    code, _ = s.rcpt(addr)
                    s.rset()
                    if code in (250, 251):
                        good.append(addr)
                except Exception:
                    break
    except Exception:
        return good
    return good


def main() -> None:
    rows = list(csv.DictReader(open(CSV, encoding="utf-8")))
    domains = {}
    for r in rows:
        if r["email"]:
            d = r["email"].split("@")[-1].lower()
            domains.setdefault(d, r["company"])
    print("доменов:", len(domains))
    found = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        fut = {pool.submit(probe, d): d for d in domains}
        for f in as_completed(fut):
            d = fut[f]
            try:
                addrs = f.result()
            except Exception:
                continue
            for a in addrs:
                found.append({"company": domains[d], "domain": d, "email": a})
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["company", "domain", "email"])
        w.writeheader()
        w.writerows(found)
    print("найдено ящиков ЛПР:", len(found))


if __name__ == "__main__":
    main()
