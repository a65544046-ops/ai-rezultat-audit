"""Unsigned supplier orders and verified bank receipts for the treasury."""
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import ssl
import uuid

from . import config, db

PATH = "/api/jp/v2/payments"
SETTINGS = ("ALFA_PAYMENT_CERT", "ALFA_PAYMENT_PRIVATE_KEY", "ALFA_PAYMENT_AUTH_FILE",
            "ALFA_PAYER_ACCOUNT", "ALFA_PAYER_BIC", "ALFA_PAYER_CORR_ACCOUNT")


def configured():
    return all(os.getenv(k) for k in SETTINGS) and all(
        Path(os.environ[k]).is_file() for k in SETTINGS[:3])


def request(method, path, payload=None):
    ctx = ssl.create_default_context()
    if os.getenv("ALFA_BANK_CA"):
        ctx.load_verify_locations(os.environ["ALFA_BANK_CA"])
    password = os.getenv("ALFA_PAYMENT_KEY_PASSWORD_FILE")
    ctx.load_cert_chain(os.environ["ALFA_PAYMENT_CERT"], os.environ["ALFA_PAYMENT_PRIVATE_KEY"],
                        Path(password).read_text().strip() if password else None)
    auth = Path(os.environ["ALFA_PAYMENT_AUTH_FILE"]).read_text().strip()
    if not re.fullmatch(r"(Bearer|ApiKey) [^\s\x00-\x1f]+", auth):
        raise ValueError("Проверьте платёжные реквизиты доступа Альфы")
    conn = HTTPSConnection("baas.alfabank.ru", context=ctx, timeout=15)
    try:
        conn.request(method, path, json.dumps(payload).encode() if payload else None,
                     {"Authorization": auth, "Accept": "application/json", "Content-Type": "application/json"})
        res = conn.getresponse()
        if res.status not in (200, 201):
            raise ValueError(f"Альфа-Банк вернул HTTP {res.status}")
        return json.load(res)
    finally:
        conn.close()


def prepare(item):
    if item["status"] != "pending" or item["reg_status"] != "approved":
        raise ValueError("Для поручения требуется открытая заявка в согласованном реестре")
    if item["pay_status"] in ("queued", "in_progress", "paid"):
        raise ValueError("Заявка уже передана другому исполнителю")
    for field in ("project", "expense_article", "counterparty", "purpose", "invoice_url"):
        if not (item[field] or "").strip():
            raise ValueError("Заполните проект, статью ДДС, получателя, назначение и приложите счёт")
    payee = str(item["bank_account"] or "")
    if not re.fullmatch(r"(?:40702|40802)\d{15}", payee):
        raise ValueError("Требуется расчётный счёт российского поставщика или ИП")
    amount = Decimal(str(item["amount"]))
    if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal("0.01")):
        raise ValueError("Недопустимая сумма поручения")
    if not re.fullmatch(r"\d{9}", item["bank_bic"] or "") or not re.fullmatch(r"\d{10}(?:\d{2})?", item["inn"] or ""):
        raise ValueError("Проверьте БИК и ИНН получателя")
    return dict(amount=float(amount), date=datetime.now(timezone(timedelta(hours=3))).date().isoformat(),
                externalId=str(uuid.uuid4()), operationCode="01", payeeAccount=payee,
                payeeBankBic=item["bank_bic"], payeeInn=item["inn"], payeeName=item["counterparty"],
                payerName=config.COMPANY, payerInn=config.COMPANY_INN, payerKpp=config.COMPANY_KPP,
                payerAccount=os.environ["ALFA_PAYER_ACCOUNT"], payerBankBic=os.environ["ALFA_PAYER_BIC"],
                payerBankCorrAccount=os.environ["ALFA_PAYER_CORR_ACCOUNT"], priority="5", purpose=item["purpose"])


def process(request_id, submit):
    if not configured():
        raise ValueError("Для Альфа API требуется подключить платёжный доступ ООО «РЕЗУЛЬТАТ»")
    with db.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        order = conn.execute("SELECT payload FROM alfa_orders WHERE request_id=?", (request_id,)).fetchone()
        if order:
            payload = json.loads(order["payload"])
            submit = False
        elif submit:
            item = conn.execute("""SELECT p.*, r.status AS reg_status FROM payment_requests p
                LEFT JOIN payment_registers r ON r.id=p.register_id WHERE p.id=?""", (request_id,)).fetchone()
            if not item:
                raise ValueError("Заявка не найдена")
            payload = prepare(item)
            conn.execute("INSERT INTO alfa_orders(request_id,payload,state) VALUES(?,?,?)",
                         (request_id,json.dumps(payload),"Ожидается квитанция"))
            conn.execute("UPDATE payment_requests SET pay_status='in_progress' WHERE id=?", (request_id,))
        else:
            raise ValueError("Заявка ещё не передавалась в Альфа API")
    # Only the first call creates an order. An ambiguous result is resolved by GET.
    result = request("POST", PATH, payload) if submit else request("GET", PATH + "/" + payload["externalId"])
    for key in ("externalId","payerAccount","payeeAccount","payeeBankBic","purpose"):
        if result.get(key) != payload[key]:
            raise ValueError("Банк не подтвердил реквизиты поручения")
    if Decimal(str(result.get("amount") or 0)) != Decimal(str(payload["amount"])):
        raise ValueError("Сумма квитанции банка расходится с заявкой")
    state = result.get("bankStatus")
    if not isinstance(state,str) or not re.fullmatch("[A-Z_]{1,40}",state):
        raise ValueError("Банк не вернул статус исполнения")
    with db.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT state FROM alfa_orders WHERE request_id=?", (request_id,)).fetchone()
        if current["state"]=="IMPLEMENTED":
            return "IMPLEMENTED"
        conn.execute("UPDATE alfa_orders SET state=?, checked_at=? WHERE request_id=?",
                     (state,db.utc_now(),request_id))
        if state == "IMPLEMENTED":
            conn.execute("""UPDATE payment_requests SET status='paid',pay_status='paid',paid_amount=?,
                paid_at=?, updated_at=? WHERE id=?""",(payload["amount"],datetime.now(timezone(timedelta(hours=3))).date().isoformat(),db.utc_now(),request_id))
            row = conn.execute("SELECT register_id FROM payment_requests WHERE id=?", (request_id,)).fetchone()
            if row["register_id"]:
                db._refresh_register_status(conn,row["register_id"])
        elif state in {"DELETED", "REFUSEDBYBANK", "REQUISITEERROR"}:
            conn.execute("UPDATE payment_requests SET pay_status='failed',pay_error=? WHERE id=?", (state,request_id))
    return state
