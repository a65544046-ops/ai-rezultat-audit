#!/usr/bin/env python3
"""Проверка адресов: MX домена + SMTP RCPT (без отправки письма)."""
from __future__ import annotations

import csv
import json
import os
import smtplib
import socket
import ssl
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path("<PROJECT_DIR>/ ")
CSV = ROOT / "Продажи" / "ЦЕЛИ-СТРОЙ.csv"
CREDS = Path(os.path.expanduser("~/Documents/deepseek-harness/default-workspace/mail/.creds.json"))
FROM = json.loads(CREDS.read_text(encoding="utf-8"))["user"]


def mx(domain: str) -> list[str]:
    try:
        import subprocess
        out = subprocess.run(["dig", "+short", "MX", domain], capture_output=True, text=True, timeout=15).stdout
        hosts = [line.split()[-1].rstrip(".") for line in out.strip().splitlines() if line.strip()]
        return hosts[:2]
    except Exception:
        return []


def check(email: str) -> str:
    domain = email.split("@")[-1]
    hosts = mx(domain)
    if not hosts:
        return "no_mx"
    try:
        with smtplib.SMTP(hosts[0], 25, timeout=15) as s:
            s.ehlo("rezultat.ru")
            s.mail(FROM)
            code, msg = s.rcpt(email)
            s.rset()
            if code in (250, 251):
                return "ok"
            if code in (550, 551, 553):
                return "no_user"
            return f"code_{code}"
    except Exception as exc:
        return "smtp_error"


def main() -> None:
    rows = list(csv.DictReader(open(CSV, encoding="utf-8")))
    todo = [r for r in rows if (r["status"] or "") in ("", "error", "pending")]
    print("проверяем:", len(todo))
    results = {}
    with ThreadPoolExecutor(max_workers=10) as pool:
        fut = {pool.submit(check, r["email"]): r["email"] for r in todo}
        for f in as_completed(fut):
            mail = fut[f]
            try:
                results[mail] = f.result()
            except Exception:
                results[mail] = "smtp_error"
    for r in rows:
        if r["email"] in results:
            r["status"] = {"ok": "", "no_mx": "invalid", "no_user": "invalid",
                           "smtp_error": "unverified"}.get(results[r["email"]], results[r["email"]])
    with open(CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["company", "site", "email", "segment", "source", "status", "sent_at"])
        w.writeheader()
        w.writerows(rows)
    from collections import Counter
    print("результаты:", dict(Counter(results.values())))


if __name__ == "__main__":
    main()
