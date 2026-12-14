#!/usr/bin/env python3
"""ВТБ H2H API: только чтение (аутентификация и список счетов).

Не подписывает и не отправляет платежи. Первый успешный запрос активирует ИБК.
Требуется сертификат УНЭП, выпущенный УЦ ВТБ, и КриптоПро CSP.
Пароль ДБО берётся из связки ключей macOS, в файлы не пишется.

Запуск:
    VTB_CERT_THUMBPRINT=<sha1> python3 collector/vtb_h2h.py --auth
    VTB_CERT_THUMBPRINT=<sha1> python3 collector/vtb_h2h.py --accounts
    python3 collector/vtb_h2h.py --check
"""
from __future__ import annotations

import argparse
import base64
import html
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ENDPOINT = "https://h2h.db.vtb.ru/bss/s/bsi.dll?soap/"
CURL = "/opt/cprocsp/bin/curl"
CERTMGR = "/opt/cprocsp/bin/certmgr"
CUST_ID = "334862229"
ACCOUNT = "40702810590810058376"
BIC = "044525411"
LOGIN = "dbo.rezultat.01"
KEYCHAIN_SERVICE = "vtb-business"
OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "live"


def password() -> str:
    p = subprocess.run(
        ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", LOGIN, "-w"],
        capture_output=True, text=True, timeout=10,
    )
    if p.returncode != 0 or not p.stdout.strip():
        raise SystemExit("Пароль ВТБ не найден в связке ключей (vtb-business / dbo.rezultat.01)")
    return p.stdout.strip()


def cert_thumbprint() -> str:
    value = (os.environ.get("VTB_CERT_THUMBPRINT") or "").replace(" ", "").lower()
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise SystemExit("Задайте VTB_CERT_THUMBPRINT — SHA1 сертификата УНЭП ВТБ (40 hex)")
    return value


def auth_xml() -> bytes:
    body = f"""<SOAP-ENV:Envelope
 xmlns:SOAP-ENC="http://schemas.xmlsoap.org/soap/encoding/"
 xmlns:SOAP-ENV="http://schemas.xmlsoap.org/soap/envelope/"
 xmlns:xsd="http://www.w3.org/2001/XMLSchema"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
 <SOAP-ENV:Body SOAP-ENC:encodingStyle="http://schemas.xmlsoap.org/soap/envelope/">
  <NS1:Authentication xmlns:NS1="urn:WSAuthentication-Authentication">
   <CustID xsi:type="xsd:int">{CUST_ID}</CustID>
  </NS1:Authentication>
 </SOAP-ENV:Body>
</SOAP-ENV:Envelope>"""
    return body.encode("windows-1251")


def accounts_xml() -> bytes:
    body = f"""<SOAP-ENV:Envelope
 xmlns:SOAP-ENC="http://schemas.xmlsoap.org/soap/encoding/"
 xmlns:SOAP-ENV="http://schemas.xmlsoap.org/soap/envelope/"
 xmlns:xsd="http://www.w3.org/2001/XMLSchema"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
 <SOAP-ENV:Body SOAP-ENC:encodingStyle="http://schemas.xmlsoap.org/soap/envelope/">
  <NS1:GetAccountsList xmlns:NS1="urn:WSGetCustomerIntf-GetAccountsList">
   <CustID xsi:type="xsd:int">{CUST_ID}</CustID>
   <Account xsi:type="xsd:string"><![CDATA[{ACCOUNT}]]></Account>
   <BIC xsi:type="xsd:string"><![CDATA[{BIC}]]></BIC>
   <RemoteUser xsi:type="xsd:string"><![CDATA[]]></RemoteUser>
  </NS1:GetAccountsList>
 </SOAP-ENV:Body>
</SOAP-ENV:Envelope>"""
    return body.encode("windows-1251")


def post(payload: bytes, headers: dict[str, str], cert: str) -> tuple[dict[str, str], bytes]:
    with tempfile.TemporaryDirectory(prefix="vtb-h2h-") as td:
        body = Path(td) / "body.xml"
        hdr = Path(td) / "headers.txt"
        cfg = Path(td) / "curl.cfg"
        cfg.write_text(
            "\n".join([
                f'url = "{ENDPOINT}"',
                'request = "POST"',
                'silent',
                'show-error',
                'max-time = 30',
                f'output = "{body}"',
                f'dump-header = "{hdr}"',
                f'cert = "{cert}"',
                'header = "Content-Type: text/xml"',
                *[f'header = "{k}: {v}"' for k, v in headers.items()],
                f'data-binary = "@{payload_path(payload, td)}"',
            ]) + "\n",
            encoding="utf-8",
        )
        cfg.chmod(0o600)
        p = subprocess.run([CURL, "--config", str(cfg)], capture_output=True, text=True, timeout=45)
        raw_headers = hdr.read_text("iso-8859-1", errors="replace") if hdr.exists() else ""
        raw_body = body.read_bytes() if body.exists() else b""
        hs: dict[str, str] = {}
        for line in raw_headers.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                hs[k.strip().lower()] = v.strip()
        if p.returncode != 0:
            raise SystemExit(f"curl rc={p.returncode}: {p.stderr.strip()[:800]}")
        return hs, raw_body


def payload_path(payload: bytes, td: str) -> Path:
    p = Path(td) / "request.xml"
    p.write_bytes(payload)
    return p


def auth(cert: str) -> str:
    token = base64.b64encode(f"{LOGIN}:{password()}".encode("utf-8")).decode("ascii")
    hs, body = post(auth_xml(), {"Authorization": f"Basic {token}"}, cert)
    cookie = hs.get("frontcookie") or hs.get("front-cookie")
    if not cookie:
        text = body.decode("utf-8", errors="replace")[:1200]
        raise SystemExit(f"ВТБ не вернул frontcookie. Ответ: {text}")
    print("Аутентификация ВТБ: frontcookie получен")
    return cookie


def accounts(cert: str) -> None:
    cookie = auth(cert)
    hs, body = post(accounts_xml(), {"frontcookie": cookie, "source": "2fa"}, cert)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "vtb_accounts.xml").write_bytes(body)
    text = body.decode("windows-1251", errors="replace")
    print("Ответ ВТБ сохранён:", OUT_DIR / "vtb_accounts.xml")
    for m in re.finditer(r"<Acc>(.*?)</Acc>", text, re.I | re.S):
        print("Счёт:", html.unescape(m.group(1)).strip())
    if "BSError" in text:
        print(text[:1200])


def check() -> None:
    print("curl:", CURL, "OK" if Path(CURL).exists() else "НЕТ")
    print("certmgr:", CERTMGR, "OK" if Path(CERTMGR).exists() else "НЕТ")
    try:
        password()
        print("Пароль ДБО: найден в связке ключей")
    except SystemExit as exc:
        print("Пароль ДБО:", exc)
    thumb = os.environ.get("VTB_CERT_THUMBPRINT", "")
    print("Сертификат ВТБ (VTB_CERT_THUMBPRINT):", thumb or "не задан")
    if Path(CERTMGR).exists():
        p = subprocess.run([CERTMGR, "-list", "-store", "uMy"], capture_output=True, text=True, timeout=20)
        subjects = re.findall(r"Subject\s*:\s*(.+)", p.stdout)
        print("Сертификаты в хранилище:")
        for s in subjects:
            print(" -", s[:180])
    print("Endpoint:", ENDPOINT, "CustID:", CUST_ID)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="проверить окружение, ничего не отправлять")
    ap.add_argument("--auth", action="store_true", help="только 2FA-аутентификация")
    ap.add_argument("--accounts", action="store_true", help="аутентификация + список счетов")
    args = ap.parse_args()
    if args.check:
        check(); return 0
    cert = cert_thumbprint()
    if args.auth:
        auth(cert); return 0
    if args.accounts:
        accounts(cert); return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
