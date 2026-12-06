#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Свежие документы из проверенных источников — без API-ключей и аккаунтов.

Использование:
    python3 tools/source_watch.py                 # за 7 дней, только налоговое
    python3 tools/source_watch.py --days 14
    python3 tools/source_watch.py --source fns
    python3 tools/source_watch.py --all           # без фильтра по ключевым словам
    python3 tools/source_watch.py --json

Источники:
  fns — новости ФНС России (nalog.gov.ru), только официальные, без перепечаток СМИ
  cp  — «горячие документы» КонсультантПлюс (consultant.ru)

Сайты Контура (kontur.ru, diadoc.ru) сюда не входят: они отдают роботам 403.
Скрипт только читает публичные страницы и ничего не сохраняет.
"""

import argparse
import datetime as dt
import json
import re
import sys
import urllib.error
import urllib.request

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/157.0 Safari/537.36"
)

SOURCES = {
    "fns": {
        "name": "ФНС",
        "url": "https://www.nalog.gov.ru/rn77/news/",
        "base": "https://www.nalog.gov.ru",
    },
    "cp": {
        "name": "КонсультантПлюс",
        "url": "https://www.consultant.ru/law/hotdocs/",
        "base": "",
    },
}

# Ключевые слова: что вообще имеет отношение к нашей бухгалтерии.
TAX_WORDS = (
    "налог", "ндс", "прибыл", "акциз", "страхов", "взнос", "отчёт", "отчет",
    "декларац", "бухгал", "упрощ", "патент", "эдо", "электронн", "подпис",
    "мчд", "довереннос", "фнс", "бюджет", "пени", "штраф", "касс", "маркиров",
    "сфр", "россстат", "росстат", "статистик", "ндфл", "енс", "самозанят",
    "контрагент", "счет-фактур", "счёт-фактур", "первичн", "учёт", "учет",
)

MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11,
    "декабря": 12,
}

FNS_ITEM = re.compile(
    r'<div class="news__time">\s*(\d{2})\.(\d{2})\.(\d{4})[^<]*</div>.*?'
    r'<a href="([^"]+)"[^>]*>\s*([^<]+?)\s*</a>',
    re.S,
)

CP_ITEM = re.compile(
    r'<div class="hot-docs-list__date">\s*(\d{1,2})\s+([а-яё]+)\s+(\d{4})\s*</div>.*?'
    r'<a class="hot-docs-list__link" href="([^"]+)"',
    re.S,
)

CP_TITLE = re.compile(r'<a class="hot-docs-list__link"[^>]*title="([^"]*)"')


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ru"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"{url}: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(f"{url}: сеть недоступна ({exc.reason})") from exc
    for enc in ("utf-8", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def unescape(text):
    return (
        text.replace("&quot;", '"')
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&amp;", "&")
        .replace("&nbsp;", " ")
        .strip()
    )


def parse_fns(html):
    out = []
    for d, m, y, href, title in FNS_ITEM.findall(html):
        if "/news/smi/" in href:  # перепечатки в СМИ — шум
            continue
        try:
            date = dt.date(int(y), int(m), int(d))
        except ValueError:
            continue
        url = href if href.startswith("http") else SOURCES["fns"]["base"] + href
        out.append({"date": date, "source": "ФНС", "title": unescape(title), "url": url})
    return out


def parse_cp(html):
    out = []
    titles = CP_TITLE.findall(html)
    for idx, (d, month, y, href) in enumerate(CP_ITEM.findall(html)):
        month_num = MONTHS.get(month.lower())
        if not month_num:
            continue
        try:
            date = dt.date(int(y), month_num, int(d))
        except ValueError:
            continue
        title = unescape(titles[idx]) if idx < len(titles) else ""
        url = href if href.startswith("http") else SOURCES["cp"]["base"] + href
        out.append({"date": date, "source": "КонсультантПлюс", "title": title, "url": url})
    return out


def is_relevant(item):
    haystack = item["title"].lower()
    return any(word in haystack for word in TAX_WORDS)


def main():
    parser = argparse.ArgumentParser(description="Свежие документы ФНС и КонсультантПлюс")
    parser.add_argument("--days", type=int, default=7, help="глубина в днях (по умолчанию 7)")
    parser.add_argument("--source", choices=sorted(SOURCES), action="append",
                        help="ограничить источником (можно повторять)")
    parser.add_argument("--all", action="store_true",
                        help="не фильтровать по налоговым ключевым словам")
    parser.add_argument("--json", action="store_true", help="вывести JSON")
    args = parser.parse_args()

    keys = args.source or sorted(SOURCES)
    items = []
    for key in keys:
        html = fetch(SOURCES[key]["url"])
        items.extend(parse_fns(html) if key == "fns" else parse_cp(html))

    cutoff = dt.date.today() - dt.timedelta(days=args.days)
    items = [i for i in items if i["date"] >= cutoff]
    total_before_filter = len(items)
    if not args.all:
        items = [i for i in items if is_relevant(i)]

    seen, unique = set(), []
    for item in sorted(items, key=lambda x: (x["date"], x["title"]), reverse=True):
        if item["url"] in seen:
            continue
        seen.add(item["url"])
        unique.append(item)

    if args.json:
        print(json.dumps(
            [dict(i, date=i["date"].isoformat()) for i in unique],
            ensure_ascii=False, indent=2,
        ))
        return

    if not unique:
        print(f"За последние {args.days} дн. нового по налоговой теме не нашлось.")
        return

    for item in unique:
        print(f"{item['date'].strftime('%d.%m')}  [{item['source']}]  {item['title']}")
        print(f"        {item['url']}")
    tail = f"Всего: {len(unique)}"
    if not args.all and total_before_filter != len(unique):
        tail += f" (отсеяно {total_before_filter - len(unique)} не про налоги)"
    print(f"\n{tail} за {args.days} дн.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
