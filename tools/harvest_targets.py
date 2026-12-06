#!/usr/bin/env python3
"""Сбор базы строительных компаний из открытых каталогов (только публичные контакты)."""
import csv
import re
import time
import urllib.request

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

TITLE = re.compile(r'builder__title[^>]*>(.*?)</h4>', re.S)
SITE = re.compile(r'<span>(https?://[^<\s]+)</span>')
MAIL = re.compile(r'<span>([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})</span>')


def clean(x: str) -> str:
    return re.sub(r"<[^>]+>", "", x).replace("&nbsp;", " ").replace("&amp;", "&").strip()


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode("utf-8", "ignore")


def main() -> None:
    rows, seen = [], set()
    for page in range(1, 41):
        url = f"https://www.dommsk.ru/realtors/page/{page}?subcat=190"
        try:
            html = fetch(url)
        except Exception as exc:
            print("пропуск", page, str(exc)[:50])
            continue
        found = 0
        parts = html.split('<div class="builder">')[1:]
        for block in parts:
            m_title = TITLE.search(block)
            m_site = SITE.search(block)
            m_mail = MAIL.search(block)
            if not m_title:
                continue
            name = clean(m_title.group(1))
            site = (m_site.group(1) if m_site else "").rstrip("/")
            mail = m_mail.group(1).lower() if m_mail else ""
            key = mail or site or name.lower()
            if not key or key in seen:
                continue
            seen.add(key)
            rows.append({"company": name, "site": site, "email": mail,
                         "source": url, "segment": "строительная компания / застройщик"})
            found += 1
        print(f"стр {page}: +{found}, всего {len(rows)}")
        if not found and page > 5:
            break
        time.sleep(0.6)
    rows.sort(key=lambda r: (not r["email"], r["company"]))
    with open("Продажи/ЦЕЛИ.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["company", "site", "email", "segment", "source"])
        w.writeheader()
        w.writerows(rows)
    with_mail = sum(1 for r in rows if r["email"])
    print(f"ИТОГО: {len(rows)} компаний, с email: {with_mail}")


if __name__ == "__main__":
    main()
