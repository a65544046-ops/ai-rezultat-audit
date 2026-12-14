"""Report only balances read directly from the company's banks."""
from datetime import datetime
from decimal import Decimal
from http.client import HTTPSConnection
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import time
from urllib.request import Request, urlopen

import cdp
from refresh_finance import MSK, post

INN = "9734027066"
BASE = Path.home() / "Library/Application Support/airezultat-air"
TLS_DIR = Path.home() / "Library/Application Support/RezultatAI/alfa/production"


def secret(name):
    proc = subprocess.run(["/usr/bin/security", "find-generic-password", "-a", INN,
                           "-s", "RezultatAI.Alfa." + name, "-w"], capture_output=True, timeout=15)
    if proc.returncode:
        raise ValueError("Связка ключей не предоставила банковские реквизиты доступа")
    return proc.stdout.decode().strip()


def alfa(account):
    ctx = ssl.create_default_context()
    for name in ("alfa-bank_st_ca_chain.cer", "russian_trusted_root_ca_pem.crt", "russian_trusted_sub_ca_pem.crt"):
        ctx.load_verify_locations(str(TLS_DIR / name))
    ctx.load_cert_chain(str(TLS_DIR / "Company.cer"), str(TLS_DIR / "Company.key"), secret("ProductionTLS"))
    host = "baas.alfabank.ru"
    conn = HTTPSConnection(host, context=ctx, timeout=12)
    try:
        try:
            conn.connect()
        except (TimeoutError, socket.gaierror):
            # This Mac's VPN resolver occasionally stalls. Resolve only the public host.
            with urlopen("https://dns.google/resolve?name=baas.alfabank.ru&type=A", timeout=8) as dns:
                addresses = [r["data"] for r in json.load(dns).get("Answer", [])
                             if r.get("type") == 1 and ipaddress.ip_address(r["data"]).is_global]
            if not addresses:
                raise OSError("DNS")
            conn.close()
            raw = socket.create_connection((addresses[0], 443), timeout=12)
            conn.sock = ctx.wrap_socket(raw, server_hostname=host)
        conn.request("GET", "/api/jp/v1/customer-info", headers={"Authorization": "ApiKey " + secret("ProductionAPI"), "Accept": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            code = ""
            try:
                error = json.loads(response.read(4096)).get("error")
                if error in {"invalid_token", "insufficient_scope"}:
                    code = " · " + error
            except (ValueError, AttributeError):
                pass
            raise ValueError(f"API Альфы вернул HTTP {response.status}{code}")
        data = json.load(response, parse_float=Decimal)
    finally:
        conn.close()
    profile = data.get("clientInfo") or data
    if str(profile.get("inn")) != INN:
        raise ValueError("API не подтвердил ИНН организации")
    for row in profile.get("accounts") or data.get("accounts") or []:
        if row.get("number") == account and row.get("amountBalance") is not None:
            amount = Decimal(str(row["amountBalance"]))
            if amount.is_finite():
                return float(amount)
    raise ValueError("API не предоставил текущий остаток зарегистрированного счёта")


def web_balance(host, url, account):
    # A new navigation is essential: a retained banking tab can show yesterday's figures.
    req = Request("http://127.0.0.1:9333/json/new?about:blank", method="PUT")
    with urlopen(req, timeout=5) as response:
        tab = json.load(response)
    ws = cdp.WS(tab["webSocketDebuggerUrl"])
    try:
        ws.call("Network.enable")
        ws.call("Network.setCacheDisabled", {"cacheDisabled": True})
        ws.call("Page.navigate", {"url": url}, timeout=18)
        for _ in range(12):
            page = cdp.evaluate(ws, "[location.origin, location.pathname,document.body?.innerText || '']")
            if page[0] == "https://id.alfabank.ru" or (page[0] == "https://db.vtb.ru" and page[1].startswith("/login")):
                raise ValueError("Банк требует вход в личный кабинет")
            if page[0] == "https://" + host:
                text = page[2]
                if re.search(r"Введите код|По логину и паролю", text, re.I):
                    raise ValueError("Банк требует подтверждения входа")
                # Accept only a balance explicitly adjacent to the registered account.
                lines = re.sub(r"[^\S\n]+", " ", text).splitlines()
                for i, line in enumerate(lines):
                    if re.sub(r"\D", "", line) != account:
                        continue
                    block = "\n".join(lines[i+1:i+5])
                    match = re.match(r"(?:Остаток по сч[её]ту|Текущий остаток)\s+([−-]?[\d ]+,\d\d) ?₽", block, re.I)
                    if match:
                        return float(match[1].replace(" ", "").replace("−", "-").replace(",", "."))
            time.sleep(1)
        raise ValueError("Банк не подтвердил остаток по зарегистрированному счёту")
    finally:
        ws.close()
        try:
            cdp.http_json("/json/close/" + tab["id"])
        except (OSError, ValueError):
            pass


def attempt(read):
    try:
        return read(), ""
    except ValueError as exc:
        # Only published diagnostics, never provider payloads.
        return None, str(exc) if str(exc).startswith(("API ", "Банк ", "Связка ")) else "Ответ банка не распознан"
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return None, "Нет соединения с источником (" + type(exc).__name__ + ")"


def main():
    accounts = json.loads((BASE / "bank-accounts.json").read_text())
    result = {}
    for key, host, url in [("alfa", "link.alfabank.ru", "https://link.alfabank.ru/"),
                           ("vtb", "db.vtb.ru", "https://db.vtb.ru/dashboard/history/semitransactions/all")]:
        amount, error = attempt(lambda: alfa(accounts[key])) if key == "alfa" else (None, "")
        source = "Альфа API"
        if amount is None:
            source = "Альфа API / " + host if key == "alfa" else host
            amount, other = attempt(lambda: web_balance(host, url, accounts[key]))
            error = ". ".join(filter(None, (error, other))) if amount is None else ""
            if amount is not None:
                source = host
        now = datetime.now(MSK).isoformat(timespec="seconds")
        result[key] = dict(checked_at=now, as_of=now if amount is not None else None,
                           amount=amount, source=source, status=error or "получено")
    report = dict(inn=INN, synced_at=datetime.now(MSK).isoformat(timespec="seconds"), banks=result)
    token = (Path.home()/".config/finresultat/ingest.token").read_text().strip()
    receipt = post("ingest", token, {"files":{"direct_bank.json":report}})
    if not receipt.get("ok") or receipt.get("files") != ["direct_bank.json"]:
        raise ValueError("Платформа не подтвердила приём статусов банков")
    tmp = BASE / "bank-receipt.tmp"
    tmp.write_text(json.dumps(dict(report=report,receipt=receipt),ensure_ascii=False,indent=2))
    tmp.replace(BASE / "bank-receipt.json")
    print(report["synced_at"], {k:v["status"] for k,v in result.items()})

if __name__ == "__main__":
    os.umask(0o077)
    main()
