"""Read the complete visible Ekstern news index for the selected company."""
import argparse
import hashlib
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, quote
from urllib.request import Request, urlopen

import cdp

SOURCE = "https://extern.kontur.ru/#/info"
INN = "9734027066"
DEFAULT_PATH = Path.home() / "Library/Application Support/airezultat-air/infoblock.json"


def read_page(ws, part, skip=0):
    expr = """
    (async () => {
      const part = %s;
      const entry = performance.getEntriesByType('resource').find(e => {
        const u = new URL(e.name);
        return u.origin === 'https://api.kontur.ru' &&
          u.pathname === '/keweb/navigation/v1/information-page/' + part;
      });
      if (!entry) return null;
      const url = new URL(entry.name);
      if (part === 'news') {
        url.searchParams.set('skip', %d);
        url.searchParams.set('take', 200);
      }
      const result = await fetch(url, {credentials: 'include'});
      if (!result.ok) throw Error('Kontur HTTP ' + result.status);
      return result.json();
    })()
    """ % (json.dumps(part), skip)
    return cdp.evaluate(ws, expr, await_promise=True)


def normalized_url(value):
    u = urlsplit((value or "").strip())
    if u.scheme == "http" and u.hostname in {"kontur-extern.ru", "www.kontur-extern.ru", "buhonline.ru", "www.buhonline.ru", "kontur.ru"}:
        u = u._replace(scheme="https")
    if u.scheme != "https" or not u.hostname or u.username or u.password:
        return ""
    query = urlencode([(k, v) for k, v in parse_qsl(u.query) if not k.startswith("utm_")])
    return urlunsplit((u.scheme, u.netloc, u.path, query, u.fragment))


def collect(ws):
    items = {}

    def add(section, title, date, url, summary="", source_id=""):
        title = (title or "").strip()
        if not title:
            raise ValueError("Пустой заголовок Инфоблока")
        link = normalized_url(url)
        key = (section, source_id or hashlib.sha256((title + link).encode()).hexdigest())
        items[key] = dict(section=section, title=title, date=(date or "")[:10],
                          url=link, summary=(summary or "").strip(), id=key[1])

    for _ in range(90):
        if cdp.evaluate(ws, "location.origin==='https://extern.kontur.ru' && document.body.innerText.includes('9734027066') && document.body.innerText.includes('Информационный блок')"):
            config = read_page(ws, "config")
            if config and read_page(ws, "news") is not None:
                break
        time.sleep(1)
    else:
        raise RuntimeError("Инфоблок выбранной организации недоступен")
    groups = [("Шпаргалки по Экстерну", config["whatsNewLinks"])]
    groups.extend((s["title"], s["links"]) for s in config["configurableSections"])
    groups.append(("Главное", config["links"]))
    for section, links in groups:
        for row in links:
            add(section, row["title"], row.get("creationTime") or row.get("newsTimeUtc"), row["url"], row.get("description"))
    skip = 0
    seen = set()
    while True:
        page = read_page(ws, "news", skip)
        rows = page["items"]
        ids = {r["id"] for r in rows}
        if page["hasMore"] and not (ids - seen):
            raise RuntimeError("Повтор страницы в архиве")
        seen.update(ids)
        for r in rows:
            add("Новое в законодательстве", r["subject"], r["date"], r["url"], r["text"], r["id"])
        skip += len(rows)
        if not page["hasMore"]:
            break
    if not seen:
        raise RuntimeError("Пустой архив новостей")
    return list(items.values())


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--output", type=Path, default=DEFAULT_PATH)
    options = args.parse_args()
    port = int(os.getenv("CDP_PORT", "9333"))
    with urlopen(Request(f"http://127.0.0.1:{port}/json/new?" + quote(SOURCE, safe=""), method="PUT"), timeout=10) as response:
        tab = json.load(response)
    ws = cdp.WS(tab["webSocketDebuggerUrl"])
    try:
        rows = collect(ws)
    finally:
        ws.close()
        with urlopen(f"http://127.0.0.1:{port}/json/close/" + tab["id"], timeout=10):
            pass
    path = options.output
    path.parent.mkdir(parents=True, exist_ok=True)
    old = json.loads(path.read_text())["items"] if path.exists() else []
    merged = {(r["section"], r["id"]): r for r in old}
    merged.update({(r["section"], r["id"]): r for r in rows})
    linked = {(r["section"], r["title"], r["date"]) for r in merged.values() if r["url"]}
    merged = {k: r for k, r in merged.items() if r["url"] or (r["section"], r["title"], r["date"]) not in linked}
    snapshot = dict(inn=INN, source=SOURCE, synced_at=datetime.now(timezone.utc).isoformat(),
                    items=sorted(merged.values(), key=lambda r: r["date"], reverse=True))
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        json.dump(snapshot, tmp, ensure_ascii=False)
    os.replace(tmp.name, path)
    print(len(rows), "записей в кабинете,", len(merged), "в архиве")


if __name__ == "__main__":
    main()
