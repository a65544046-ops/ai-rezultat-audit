#!/usr/bin/env python3
"""Согласование платежей в Telegram с кнопками и заявками на оплату.

Команды:
  python3 tools/approvals.py send <json-файл>   — отправить карточку с кнопками
  python3 tools/approvals.py poll               — слушать нажатия кнопок
  python3 tools/approvals.py status             — показать состояние

Состояние: Работа/<дата>/заявки-состояние.json
Реестр согласованных: Работа/<дата>/ЗАЯВКИ-НА-ОПЛАТУ.md
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(ROOT, "ТГ-бот", ".env")
WORK = os.path.join(ROOT, "Работа", "2026-11-20")
STATE = os.path.join(WORK, "заявки-состояние.json")
REGISTRY = os.path.join(WORK, "ЗАЯВКИ-НА-ОПЛАТУ.md")
REJECTS = os.path.join(WORK, "ОТКЛОНЁННЫЕ-ПЛАТЕЖИ.md")
API = "https://api.telegram.org"


def load_env() -> dict:
    env = {}
    with open(ENV_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k] = v
    return env


def api_call(method: str, payload: dict | None = None, token: str | None = None) -> dict:
    token = token or load_env()["BOT_TOKEN"]
    data = json.dumps(payload or {}).encode()
    req = urllib.request.Request(
        f"{API}/bot{token}/{method}", data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return json.loads(e.read().decode())


def now_msk() -> str:
    return datetime.now(timezone(timedelta(hours=3))).strftime("%d.%m.%Y %H:%M")


def load_state() -> dict:
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    return {"offset": 0, "payments": {}, "awaiting_reason": None}


def save_state(st: dict) -> None:
    os.makedirs(WORK, exist_ok=True)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


def ensure_registry() -> None:
    if not os.path.exists(REGISTRY):
        with open(REGISTRY, "w", encoding="utf-8") as f:
            f.write(
                "# 💰 Заявки на оплату\n\n"
                "Согласованные владельцем платежи. Согласование **не равно подписи в банке**:\n"
                "подписывает владелец УКЭП, после подписи статус меняется на «оплачен».\n\n"
                "| № | Дата | Контрагент | Сумма, ₽ | Проект | Статья | Статус |\n"
                "|---|---|---|---:|---|---|---|\n"
            )


def card_text(p: dict) -> str:
    return (
        "🏦 <b>Согласование платежа № {num}</b>\n\n"
        "<b>{amount} ₽</b>\n"
        "{payee}\n"
        "Назначение: {purpose}\n"
        "КБК {kbk} · статус {status}\n\n"
        "<b>Аналитика</b>\n"
        "• проект: {project}\n"
        "• статья: {article}\n"
        "• контрагент: {counterparty}\n\n"
        "Счёт списания: {account}\n"
        "Согласование ≠ подпись в банке."
    ).format(**p)


def send_approval(payload_path: str) -> None:
    with open(payload_path, encoding="utf-8") as f:
        p = json.load(f)
    pid = p.get("id") or p["num"]
    st = load_state()
    st["payments"][pid] = dict(p, status="pending", sent_at=now_msk(), decision=None)
    save_state(st)

    env = load_env()
    keyboard = {
        "inline_keyboard": [
            [
                {"text": "✅ Согласовать", "callback_data": f"approve:{pid}"},
                {"text": "❌ Отклонить", "callback_data": f"reject:{pid}"},
            ]
        ]
    }
    res = api_call(
        "sendMessage",
        {
            "chat_id": int(env["OWNER_CHAT_ID"]),
            "text": card_text(p),
            "parse_mode": "HTML",
            "reply_markup": keyboard,
        },
        token=env["BOT_TOKEN"],
    )
    print("sent", res.get("ok"), res.get("result", {}).get("message_id"))


def append_registry(p: dict) -> None:
    ensure_registry()
    with open(REGISTRY, "a", encoding="utf-8") as f:
        f.write(
            "| {num} | {date} | {payee_short} | {amount} | {project} | {article} | согласован |\n".format(
                num=p["num"],
                date=p.get("date", now_msk()[:10]),
                payee_short=p.get("payee_short", p["payee"]),
                amount=p["amount"],
                project=p["project"],
                article=p["article"],
            )
        )


def append_reject(p: dict, reason: str) -> None:
    if not os.path.exists(REJECTS):
        with open(REJECTS, "w", encoding="utf-8") as f:
            f.write("# ❌ Отклонённые платежи\n\n| № | Дата | Сумма, ₽ | Причина | Статус |\n|---|---|---:|---|---|\n")
    with open(REJECTS, "a", encoding="utf-8") as f:
        f.write(f"| {p['num']} | {now_msk()} | {p['amount']} | {reason} | отклонён |\n")


def poll() -> None:
    env = load_env()
    token, chat = env["BOT_TOKEN"], int(env["OWNER_CHAT_ID"])
    st = load_state()
    print("polling started", flush=True)
    while True:
        try:
            res = api_call(
                "getUpdates",
                {"offset": st["offset"], "timeout": 50, "allowed_updates": ["callback_query", "message"]},
                token=token,
            )
        except Exception as e:  # сеть
            print("poll error:", e, flush=True)
            time.sleep(5)
            continue
        if not res.get("ok"):
            time.sleep(3)
            continue
        for upd in res.get("result", []):
            st["offset"] = upd["update_id"] + 1
            if "callback_query" in upd:
                cb = upd["callback_query"]
                data = cb.get("data", "")
                action, _, pid = data.partition(":")
                p = st["payments"].get(pid)
                if not p:
                    api_call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Платёж не найден"}, token=token)
                    continue
                if action == "approve" and p["status"] == "pending":
                    p["status"] = "approved"
                    p["decision"] = now_msk()
                    append_registry(p)
                    api_call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Согласовано"}, token=token)
                    api_call(
                        "sendMessage",
                        {
                            "chat_id": chat,
                            "text": (
                                f"✅ Платёж № {p['num']} на {p['amount']} ₽ согласован.\n"
                                f"Проект: {p['project']} · Статья: {p['article']} · {p['counterparty']}\n\n"
                                "Добавлен в «Заявки на оплату». Подпись в банке — отдельный шаг."
                            ),
                            "reply_markup": {"inline_keyboard": [[{"text": "Подписать в банке", "callback_data": f"sign:{pid}"}]]},
                        },
                        token=token,
                    )
                elif action == "reject" and p["status"] == "pending":
                    p["status"] = "rejected"
                    st["awaiting_reason"] = pid
                    api_call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Отклонено"}, token=token)
                    api_call(
                        "sendMessage",
                        {
                            "chat_id": chat,
                            "text": f"❌ Платёж № {p['num']} отклонён.\nНапишите причину — передам исполнителю и пересоберу платёж по правилам.",
                            "reply_markup": {"force_reply": True, "input_field_placeholder": "Причина отклонения"},
                        },
                        token=token,
                    )
                elif action == "sign":
                    api_call(
                        "answerCallbackQuery",
                        {"callback_query_id": cb["id"], "text": "Подпись — в банке, нужен УКЭП"},
                        token=token,
                    )
            elif "message" in upd:
                msg = upd["message"]
                text = (msg.get("text") or "").strip()
                pid = st.get("awaiting_reason")
                if pid and pid in st["payments"] and text:
                    p = st["payments"][pid]
                    p["reason"] = text
                    p["status"] = "rejected"
                    append_reject(p, text.replace("|", "/"))
                    st["awaiting_reason"] = None
                    api_call(
                        "sendMessage",
                        {"chat_id": chat, "text": f"Принято. Причина по платежу № {p['num']}: «{text}». Пересобираю по правилам."},
                        token=token,
                    )
            save_state(st)
        save_state(st)


def status() -> None:
    st = load_state()
    print(json.dumps(st["payments"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "send":
        send_approval(sys.argv[2])
    elif cmd == "poll":
        poll()
    else:
        status()
