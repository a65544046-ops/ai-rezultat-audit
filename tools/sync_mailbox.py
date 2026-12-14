"""Synchronize the corporate Mail.ru inbox index using its signed-in Mac session."""
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

import cdp
from refresh_finance import post

ACCOUNT = "<MAIL_ACCOUNT>"
INBOX = "https://e.mail.ru/inbox/"
READ = """(() => {
  const account = document.querySelector('.ph-project__account')?.getAttribute('aria-label');
  if (location.origin !== 'https://e.mail.ru' || location.pathname.replace(/\\/$/, '') !== '/inbox' || account !== %s) return null;
  const nav = [...document.querySelectorAll('a.nav__item')].filter(a =>
    a.origin === location.origin && a.querySelector('.nav__folder-name__txt'));
  const folder = nav.find(a => a.pathname.replace(/\\/$/, '') === '/inbox');
  if (!folder) return null;
  const links = [...document.querySelectorAll('a.js-letter-list-item')].filter(a =>
    a.origin === location.origin && a.pathname.startsWith('/inbox/'));
  if (!links.length && !/в этой папке пока нет писем|в папке нет писем|во входящих пока пусто/i.test(document.body.innerText)) return null;
  return {
    folders: nav.map(a => ({name:a.querySelector('.nav__folder-name__txt').innerText.trim(),url:a.origin+a.pathname})),
    unread: folder.querySelector('.badge__text')?.innerText.trim() || null,
    items: links.slice(0,40).map(a => ({
      sender:a.querySelector('.ll-crpt')?.textContent.trim() || '',
      subject:a.querySelector('.ll-sj')?.textContent.trim() || '',
      date:a.querySelector('.llc__item_date')?.getAttribute('title') || a.querySelector('.llc__item_date')?.innerText.trim() || '',
      unread:a.classList.contains('llc_new'),url:a.origin+a.pathname
    }))
  };
})()""" % json.dumps(ACCOUNT)


def main():
    endpoint = "http://127.0.0.1:" + os.environ.get("CDP_PORT", "9333")
    with urlopen(Request(endpoint + "/json/new?" + quote(INBOX, safe=""), method="PUT"), timeout=10) as response:
        tab = json.load(response)
    ws = cdp.WS(tab["webSocketDebuggerUrl"])
    try:
        for _ in range(60):
            result = cdp.evaluate(ws, READ)
            if result is not None:
                break
            time.sleep(1)
        else:
            raise RuntimeError("Сессия корпоративного ящика не подтвердила список входящих")
    finally:
        ws.close()
        with urlopen(endpoint + "/json/close/" + tab["id"], timeout=10):
            pass
    for row in result["items"]:
        if re.search(r"одноразов|код.{0,16}(подтвержден|вход|доступ|проверк)|verification code|security code|пароль", row["subject"], re.I):
            row["subject"] = "Уведомление безопасности"
    result.update(account=ACCOUNT, synced_at=datetime.now(timezone.utc).isoformat())
    token = (Path.home() / ".config/finresultat/ingest.token").read_text().strip()
    receipt = post("ingest", token, {"files": {"mailbox.json": result}})
    if not receipt.get("ok") or receipt["files"] != ["mailbox.json"]:
        raise RuntimeError("Приём почтового списка не подтверждён")
    print(result["synced_at"], len(result["items"]), "входящих цепочек,", len(result["folders"]), "папок")


if __name__ == "__main__":
    main()
