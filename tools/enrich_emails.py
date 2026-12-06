#!/usr/bin/env python3
"""Дозаполнение e-mail: берём сайт компании и ищем публичный адрес на главной и /contacts."""
import concurrent.futures as cf
import csv
import re
import urllib.request

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
MAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
BAD = re.compile(r"(\.png|\.jpg|\.svg|example|sentry|wixpress|@2x|domain\.|@mail\.ru$)", re.I)
PATHS = ["", "/contacts", "/kontakty", "/contact", "/about"]


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read(400_000).decode("utf-8", "ignore")


def find_email(site: str) -> str:
    if not site.startswith("http"):
        site = "http://" + site
    base = site.rstrip("/")
    for path in PATHS:
        try:
            html = fetch(base + path)
        except Exception:
            continue
        mails = [m.lower() for m in MAIL.findall(html) if not BAD.search(m)]
        pref = [m for m in mails if m.startswith(("info@", "sales@", "zakaz@", "office@", "mail@", "b2b@", "pr@"))]
        if pref:
            return pref[0]
        if mails:
            return mails[0]
    return ""


def main() -> None:
    rows = list(csv.DictReader(open("Продажи/ЦЕЛИ.csv", encoding="utf-8")))
    todo = [r for r in rows if not r["email"] and r["site"]]
    print("дозаполняем:", len(todo))
    with cf.ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(find_email, r["site"]): r for r in todo}
        done = 0
        for fut in cf.as_completed(futures):
            r = futures[fut]
            try:
                mail = fut.result()
            except Exception:
                mail = ""
            if mail:
                r["email"] = mail
            done += 1
            if done % 50 == 0:
                print("обработано", done)
    with open("Продажи/ЦЕЛИ.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["company", "site", "email", "segment", "source"])
        w.writeheader()
        w.writerows(rows)
    print("с email теперь:", sum(1 for r in rows if r["email"]))


if __name__ == "__main__":
    main()
