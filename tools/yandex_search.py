#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Поиск по рунету через Yandex Search API v2 (Yandex Cloud).

Использование:
    python3 tools/yandex_search.py "изменения НДС 2027"
    python3 tools/yandex_search.py "письма ФНС" --site nalog.gov.ru --limit 5
    python3 tools/yandex_search.py "..." --json      # сырой ответ

Ключ берётся из переменных окружения YANDEX_SEARCH_API_KEY / YANDEX_FOLDER_ID
или из файла ~/.config/yandex-search/credentials.json:
    {"api_key": "...", "folder_id": "..."}

Скрипт не пишет ничего на диск и не логирует ключ.
"""

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

ENDPOINT = "https://searchapi.api.cloud.yandex.net/v2/web/search"
CRED_PATH = os.path.expanduser("~/.config/yandex-search/credentials.json")


def load_credentials():
    key = os.environ.get("YANDEX_SEARCH_API_KEY")
    folder = os.environ.get("YANDEX_FOLDER_ID")
    if key and folder:
        return key.strip(), folder.strip()
    if os.path.exists(CRED_PATH):
        try:
            with open(CRED_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            key = key or data.get("api_key")
            folder = folder or data.get("folder_id")
        except Exception as exc:  # noqa: BLE001
            sys.exit(f"Не смог прочитать {CRED_PATH}: {exc}")
    if not key or not folder:
        sys.exit(
            "Нет ключа Yandex Search API.\n"
            "Заведите сервисный аккаунт в Yandex Cloud с ролью search-api.webSearch.user,\n"
            "выпустите API-ключ и сохраните его так:\n"
            f"  mkdir -p {os.path.dirname(CRED_PATH)} && chmod 700 {os.path.dirname(CRED_PATH)}\n"
            f"  cat > {CRED_PATH} <<'EOF'\n"
            '  {"api_key": "AQVN...", "folder_id": "b1g..."}\n'
            "  EOF\n"
            f"  chmod 600 {CRED_PATH}\n"
            "Или задайте переменные окружения YANDEX_SEARCH_API_KEY и YANDEX_FOLDER_ID."
        )
    return key.strip(), folder.strip()


def request_search(query, folder_id, api_key, limit):
    body = {
        "query": {
            "searchType": "SEARCH_TYPE_RU",
            "queryText": query,
        },
        "folderId": folder_id,
        "responseFormat": "FORMAT_XML",
    }
    payload = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=payload, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Api-Key {api_key}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:800]
        sys.exit(f"HTTP {exc.code} от Search API: {detail}")
    except urllib.error.URLError as exc:
        sys.exit(f"Сеть недоступна: {exc.reason}")
    return raw


def extract_xml(raw):
    """Ответ v2 может быть JSON с base64-XML, JSON с xml-строкой или сразу XML."""
    text = raw.strip()
    if text.startswith("<"):
        return text
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text
    for field in ("rawData", "xml", "response"):
        value = data.get(field)
        if isinstance(value, str) and value:
            try:
                return base64.b64decode(value).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                return value
    if "error" in data:
        sys.exit(f"Ошибка Search API: {json.dumps(data['error'], ensure_ascii=False)[:800]}")
    return text


def strip_tags(node):
    return "".join(node.itertext()).strip() if node is not None else ""


def parse_docs(xml_text, limit):
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        sys.exit(f"Не разобрал XML. Первые 800 символов ответа:\n{xml_text[:800]}")
    docs = []
    for doc in root.iter("doc"):
        url = strip_tags(doc.find("url"))
        title = strip_tags(doc.find("title"))
        passages = [strip_tags(p) for p in doc.iter("passage")]
        snippet = " ".join(p for p in passages if p)[:400]
        if url or title:
            docs.append({"title": title, "url": url, "snippet": snippet})
        if len(docs) >= limit:
            break
    return docs


def main():
    parser = argparse.ArgumentParser(description="Поиск по рунету через Yandex Search API v2")
    parser.add_argument("query", help="поисковый запрос")
    parser.add_argument("--limit", type=int, default=10, help="сколько результатов (по умолчанию 10)")
    parser.add_argument("--site", default=None, help="ограничить доменом, например nalog.gov.ru")
    parser.add_argument("--json", action="store_true", help="вывести сырой ответ API")
    args = parser.parse_args()

    api_key, folder_id = load_credentials()

    query = args.query
    if args.site:
        query = f"{query} site:{args.site}"

    raw = request_search(query, folder_id, api_key, args.limit)
    if args.json:
        print(raw)
        return

    docs = parse_docs(extract_xml(raw), args.limit)
    if not docs:
        sys.exit("Поиск не вернул документов. Проверьте запрос или формат ответа (--json).")

    for i, doc in enumerate(docs, 1):
        print(f"{i}. {doc['title']}\n   {doc['url']}")
        if doc["snippet"]:
            print(f"   {doc['snippet']}")
        print()


if __name__ == "__main__":
    main()
