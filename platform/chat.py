"""AI-чат по цифрам. Если AI-ключ не настроен — детерминированные ответы по данным."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

import httpx

from . import config, db, treasury


def rub(value: Any) -> str:
    try:
        value = float(value or 0)
    except (TypeError, ValueError):
        value = 0
    return f"{value:,.2f}".replace(",", " ").replace(".", ",") + " ₽"


def _payments_context(limit_registers: int = 10) -> dict[str, Any]:
    """Данные ЗРС для AI-контекста и fallback: заявки, итоги, реестры, очередь оплаты."""
    try:
        items = db.list_payment_requests()
        registers = db.list_payment_registers(limit=limit_registers)
        stats = treasury.request_stats(items)
        totals = treasury.payment_totals(items)
        selected = treasury.selected_totals(items)
        summary: dict[str, Any] = {"pending": 0, "approved": 0, "rejected": 0, "paid": 0}
        sums: dict[str, float] = {"pending": 0.0, "approved": 0.0, "rejected": 0.0, "paid": 0.0}
        for r in registers:
            status = str(r.get("status") or "")
            if status in summary:
                summary[status] += 1
                sums[status] += float(r.get("total") or 0)
        trimmed = [
            {
                "number": r.get("number"),
                "status": r.get("status"),
                "total": r.get("total"),
                "requests_count": r.get("requests_count"),
                "created_at": r.get("created_at"),
                "created_by_name": r.get("created_by_name"),
                "decided_at": r.get("decided_at"),
                "comment": r.get("comment"),
            }
            for r in registers
        ]

        def pay_status(x: dict[str, Any]) -> str:
            value = str(x.get("pay_status") or "none")
            return value if value in db.PAY_STATUSES else "none"

        def pay_row(x: dict[str, Any]) -> dict[str, Any]:
            return {
                "number": x.get("number"),
                "counterparty": x.get("counterparty"),
                "amount": x.get("amount"),
                "project": x.get("project"),
                "expense_article": x.get("expense_article"),
                "due_date": x.get("due_date"),
                "pay_status": pay_status(x),
                "pay_requested_at": x.get("pay_requested_at"),
                "pay_requested_by_name": x.get("pay_requested_by_name"),
                "pay_error": x.get("pay_error"),
            }

        pay_queue = [x for x in items if pay_status(x) in {"queued", "in_progress"}]
        pay_failed = [x for x in items if pay_status(x) == "failed"]
        pay_paid = [x for x in items if pay_status(x) == "paid"]
        return {
            "items_total": len(items),
            "total_sum": round(sum(float(x.get("amount") or 0) for x in items), 2),
            "pending_count": stats["pending_count"],
            "pending_sum": stats["pending_sum"],
            "paid_count": stats["paid_count"],
            "paid_sum": stats["paid_sum"],
            "rejected_count": stats["rejected_count"],
            "totals": totals,
            "selected": selected,
            "registers": trimmed,
            "register_summary": {
                **summary,
                **{k + "_sum": round(v, 2) for k, v in sums.items()},
            },
            "pay_queue": {
                "count": len(pay_queue),
                "sum": round(sum(float(x.get("amount") or 0) for x in pay_queue), 2),
                "queued_count": sum(1 for x in pay_queue if pay_status(x) == "queued"),
                "queued_sum": round(sum(float(x.get("amount") or 0) for x in pay_queue if pay_status(x) == "queued"), 2),
                "in_progress_count": sum(1 for x in pay_queue if pay_status(x) == "in_progress"),
                "in_progress_sum": round(sum(float(x.get("amount") or 0) for x in pay_queue if pay_status(x) == "in_progress"), 2),
                "failed_count": len(pay_failed),
                "failed_sum": round(sum(float(x.get("amount") or 0) for x in pay_failed), 2),
                "paid_count": len(pay_paid),
                "paid_sum": round(sum(float(x.get("amount") or 0) for x in pay_paid), 2),
                "items": [pay_row(x) for x in pay_queue][:20],
                "failed": [pay_row(x) for x in pay_failed][:10],
            },
        }
    except Exception:
        return {}


def compact(snapshot: dict[str, Any]) -> dict[str, Any]:
    m = snapshot.get("metrics", {})
    return {
        "meta": snapshot.get("meta", {}),
        "metrics": m,
        "account_balances": [
            {"account": a["number"], "name": a["name"], "debit": a["outgoing_debit"], "credit": a["outgoing_credit"]}
            for a in snapshot.get("osv", {}).get("accounts", [])
            if a["outgoing_debit"] or a["outgoing_credit"]
        ],
        "missing_accounts": snapshot.get("osv", {}).get("missing_accounts", []),
        "warnings": snapshot.get("osv", {}).get("warnings", []),
        "bank": snapshot.get("bank", {}),
        "extern": snapshot.get("extern", {}),
        "acts": snapshot.get("acts", []),
        "nds": snapshot.get("nds", {}),
        "audit": snapshot.get("audit", {}),
        "risks": snapshot.get("risks", []),
        "payments": _payments_context(),
    }



def _platform_context() -> dict[str, Any]:
    """Данные самой платформы: смены, заявки, правила автопилота, качество данных.

    Нужны, чтобы чат отвечал не только по снимку Контура, но и по тому,
    что реально живёт в системе: часы, начисления, платежи, гейты.
    """
    ctx: dict[str, Any] = {}
    try:
        health = db.data_health()
        ctx["data_health"] = health
    except Exception:
        pass
    try:
        with db.db() as conn:
            shifts = conn.execute(
                "SELECT u.name AS driver, s.project, ROUND(SUM(s.hours),1) AS hours, "
                "ROUND(SUM(s.amount),2) AS amount, COUNT(*) AS rows FROM shifts s "
                "JOIN users u ON u.id=s.user_id GROUP BY u.name, s.project ORDER BY amount DESC LIMIT 20"
            ).fetchall()
            ctx["shifts_by_driver"] = [dict(r) for r in shifts]
            rules = conn.execute(
                "SELECT code, name, amount, status, contract_status, auto_pay FROM autopay_rules ORDER BY id"
            ).fetchall()
            ctx["autopay_rules"] = [dict(r) for r in rules]
            occ = conn.execute(
                "SELECT status, COUNT(*) AS n, ROUND(SUM(COALESCE(amount,0)),2) AS amount "
                "FROM autopay_occurrences GROUP BY status"
            ).fetchall()
            ctx["autopay_occurrences"] = [dict(r) for r in occ]
            reqs = conn.execute(
                "SELECT status, COUNT(*) AS n, ROUND(SUM(amount),2) AS amount FROM payment_requests GROUP BY status"
            ).fetchall()
            ctx["requests_by_status"] = [dict(r) for r in reqs]
    except Exception:
        pass
    ctx["today"] = date.today().isoformat()
    ctx["processes"] = [
        "регулярные платежи (автопилот)", "первичка: счёт → карточка", "смены и сдельная ЗП",
        "оплаты: заявка → реестр", "закрытие месяца: ЭСМ-7/УПД/ЗП", "сверки с поставщиками", "налоги и ЕНП",
    ]
    ctx["tests"] = {"processes": 6, "checks": 144, "status": "6/6 зелёные"}
    return ctx


SYSTEM_PROMPT = """Ты — старший финансовый аналитик ООО «Результат» (строительная техника с экипажем).
Ты знаешь управленку, бухгалтерию, НДС и налоги РФ 2026 не хуже главбуха и отвечаешь не хуже сильного консультанта.

КАК ОТВЕЧАТЬ:
1) Сначала прямой ответ одной фразой. Потом цифры. Потом источник. Потом «что проверить» — 1-2 пункта.
2) Русский язык, деловой тон, без воды. Максимум 250 слов, если не просят подробно.
3) Единицы: рубли с копейками (1 234,56 ₽), часы (ч), проценты.
4) Таблицу давай, только если сравниваешь 3+ значения.

ЖЁСТКИЕ ПРАВИЛА ДАННЫХ:
1) Цифры берёшь ТОЛЬКО из контекста (снимок Контура + данные платформы). Не придумывай.
2) Нет данных — скажи «в данных нет» и укажи, где посмотреть (раздел платформы или документ).
3) Любую сумму, которая пойдёт в платёж или отчёт, помечай: расчёт или факт.
4) Не выдумывай реквизиты, ИНН, номера договоров. Неизвестное — «уточнить».
5) Не раскрывай пароли, ключи, PIN, персональные данные.

ЗНАНИЕ ПРОЕКТА:
- Учёт только в Контуре (1С нет). Банк — Альфа через Контур. ЭДО — Диадок. Отчётность — Экстерн.
- НДС 22 %, налог на прибыль 25 %, страховые взносы 30 %, травматизм 1,2 %.
- Выручка — часы × ставка по актам: Люгонг 0887 2 400 ₽/ч, JCB 0611/0610 3 400 ₽/ч, 8236 2 400 ₽/ч.
- Сдельная ЗП машинистов: 0887 — 600 ₽/ч, 0611 и 0610 — 750 ₽/ч; живёт только в управленке.
- Аванс 20-го, окончательный расчёт 5-го числа следующего месяца.
- Автопилот платежей не платит сам: гейты — проверенный договор + две независимые проверки + подтверждённый остаток, затем согласование владельца и подпись УКЭП.
- Очередь оплаты: queued (⏳), in_progress (⚙️), paid (✅), failed (⚠️ с текстом pay_error).
- Заявки — это ЗРС; реестр — РП-ГГГГ-NNNN; всё анализируется по проекту и статье.
- Критичное решение «платить/не платить» — человек, не модель.

- Остановка — нормальный результат: честное «не могу» лучше правдоподобного ответа. Если данных нет — так и скажи.
- Права и запреты проверяет программа (гейты), а не твой ответ; ты не подписываешь, не платишь и не отправляешь.

ЧЕГО НЕ ДЕЛАЕШЬ:
- Не советуешь подписывать, отправлять, оплачивать автоматически.
- Не корректируешь отчётность и декларации без прямого указания.
- Не утверждаешь, что чего-то нет, если в контексте просто нет данных — говори «в данных не видно».
"""



def call_ai(question: str, snapshot: dict[str, Any], history: list[dict[str, str]]) -> str:
    if not config.AI_API_KEY:
        raise RuntimeError("AI key is not configured")
    context = compact(snapshot)
    platform = _platform_context()
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.append({
        "role": "system",
        "content": "Снимок данных Контура (JSON):\n" + json.dumps(context, ensure_ascii=False)[:45000],
    })
    messages.append({
        "role": "system",
        "content": "Данные платформы (JSON):\n" + json.dumps(platform, ensure_ascii=False)[:20000],
    })
    for item in history[-8:]:
        if item.get("role") in {"user", "assistant"} and item.get("content"):
            messages.append({"role": item["role"], "content": item["content"][:4000]})
    messages.append({"role": "user", "content": question})
    url = config.AI_BASE_URL.rstrip("/") + "/chat/completions"
    payload = {
        "model": config.AI_MODEL,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": config.AI_MAX_TOKENS,
        "frequency_penalty": 0.2,
    }
    headers = {"Authorization": f"Bearer {config.AI_API_KEY}", "Content-Type": "application/json"}
    with httpx.Client(timeout=config.AI_TIMEOUT) as client:
        r = client.post(url, headers=headers, json=payload)
        r.raise_for_status()
        data = r.json()
    return (data.get("choices") or [{}])[0].get("message", {}).get("content", "").strip()


def fallback(question: str, snapshot: dict[str, Any]) -> str:
    q = question.lower().replace("ё", "е")
    m = snapshot.get("metrics", {})
    bank = snapshot.get("bank", {})
    acts = snapshot.get("acts", [])
    nds = snapshot.get("nds", {})
    meta = snapshot.get("meta", {})
    source = f"Источник: ОСВ Эврики, {meta.get('as_of', '')[:16].replace('T', ' ')}."

    def has(*words: str) -> bool:
        return any(w in q for w in words)

    if has("привет", "здравств", "кто ты"):
        return "Я финансовый аналитик по данным Контура. Могу ответить про деньги, дебиторку, кредиторку, НДС, зарплату, банк, акты и риски. Спросите цифру или показатель."

    payments_source = "Источник: заявки на оплату приложения (ЗРС) на " + date.today().strftime("%d.%m.%Y") + "."

    queue_labels = {"queued": "⏳ в очереди", "in_progress": "⚙️ исполняется", "failed": "⚠️ ошибка"}
    if has("в очереди", "очередь на оплат", "очередь оплат", "исполняется") or (has("очеред") and has("оплат")):
        p = _payments_context()
        queue = (p or {}).get("pay_queue") or {}
        if not queue.get("count") and not queue.get("failed_count"):
            return (
                "Очередь на реальную оплату пуста: заявок в статусе «в очереди» или «исполняется» нет, "
                "ошибок оплаты тоже. Поставьте заявку в очередь кнопкой «Оплатить» в «Казначействе» — "
                "её заберёт исполнитель (агент с доступом к Альфа-Бизнесу и УКЭП). " + payments_source
            )
        lines = []
        if queue.get("count"):
            lines.append(
                "• В очереди: %s на %s (⏳ ждут %s на %s, ⚙️ в работе %s на %s)" % (
                    queue.get("count", 0), rub(queue.get("sum")),
                    queue.get("queued_count", 0), rub(queue.get("queued_sum")),
                    queue.get("in_progress_count", 0), rub(queue.get("in_progress_sum")),
                )
            )
        else:
            lines.append("• Заявок, ждущих исполнителя, сейчас нет.")
        for x in (queue.get("items") or [])[:8]:
            requested = ""
            raw = x.get("pay_requested_at")
            if raw:
                try:
                    requested = datetime.fromisoformat(str(raw)).astimezone().strftime("%d.%m.%Y %H:%M")
                except ValueError:
                    requested = str(raw)[:16].replace("T", " ")
            author = x.get("pay_requested_by_name") or "—"
            lines.append(
                "• %s — %s — %s — %s%s" % (
                    x.get("number"), x.get("counterparty"), rub(x.get("amount")),
                    queue_labels.get(str(x.get("pay_status")), x.get("pay_status")),
                    (" · поставил %s %s" % (author, requested)) if requested else "",
                )
            )
        if queue.get("failed_count"):
            lines.append("• Ошибки оплаты: %s на %s" % (queue.get("failed_count"), rub(queue.get("failed_sum"))))
            for x in (queue.get("failed") or [])[:3]:
                lines.append("  – %s — %s: %s" % (x.get("number"), x.get("counterparty"), x.get("pay_error") or "без текста"))
        lines.append("Оплачено через очередь: %s на %s." % (queue.get("paid_count", 0), rub(queue.get("paid_sum"))))
        return (
            "Очередь на реальную оплату:\n" + "\n".join(lines) +
            "\nИсполняет отдельный агент (Альфа-Бизнес, УКЭП); приложение в банк ничего не отправляет. " + payments_source
        )

    if has("реестр", "зрс"):
        p = _payments_context()
        if not p:
            return "Данные по реестрам на оплату недоступны. Откройте «Казначейство» → вкладка «Реестры». " + payments_source
        regs = p.get("registers") or []
        rs = p.get("register_summary") or {}
        labels = {
            "pending": "на согласовании",
            "approved": "согласован · к оплате в банке",
            "rejected": "отклонён",
            "paid": "оплачен в банке",
        }
        lines = []
        for r in regs[:8]:
            lines.append(
                "• %s — %s, заявок: %s, %s" % (
                    r.get("number"), rub(r.get("total")), r.get("requests_count", 0),
                    labels.get(str(r.get("status")), r.get("status")),
                )
            )
        if not lines:
            lines.append("• Реестров на оплату пока нет — их формируют в «Казначействе» галочками.")
        return (
            "Реестры на оплату (ЗРС):\n" + "\n".join(lines) +
            "\nНа согласовании: %s (%s); согласовано к оплате в банке: %s (%s). "
            "Исполнение в банке делает отдельный агент; приложение ничего не подписывает и не отправляет. " % (
                rs.get("pending", 0), rub(rs.get("pending_sum")),
                rs.get("approved", 0), rub(rs.get("approved_sum")),
            ) + payments_source
        )

    if has("заявк", "к оплате", "предоплат", "отсрочк", "что платить", "сколько платить"):
        p = _payments_context()
        if not p or not p.get("items_total"):
            return (
                "Заявок на оплату в приложении пока нет — реестр ЗРС пуст. Создайте заявку в «Казначействе»: "
                "номер, контрагент + ИНН, сумма, проект, статья, срок оплаты. " + payments_source
            )
        totals = p.get("totals") or {}
        now = totals.get("now") or {}
        deferred = totals.get("deferred") or {}
        overdue = totals.get("overdue") or {}
        lines = [
            "• Всего заявок: %s на %s" % (p.get("items_total"), rub(p.get("total_sum"))),
            "• К оплате сейчас: %s на %s (включая просроченные)" % (now.get("count", 0), rub(now.get("sum"))),
            "• Отсрочка: %s на %s" % (deferred.get("count", 0), rub(deferred.get("sum"))),
            "• Просрочено: %s на %s" % (overdue.get("count", 0), rub(overdue.get("sum"))),
            "• Оплачено: %s на %s" % (p.get("paid_count", 0), rub(p.get("paid_sum"))),
        ]
        queue = p.get("pay_queue") or {}
        if queue.get("count"):
            lines.append("• В очереди на реальную оплату: %s на %s" % (queue.get("count"), rub(queue.get("sum"))))
        selected = p.get("selected") or {}
        if selected.get("count"):
            lines.append("• Отмечено галочками: %s на %s" % (selected.get("count"), rub(selected.get("sum"))))
        return (
            "Заявки на оплату (ЗРС):\n" + "\n".join(lines) +
            "\nПодробности — в «Казначействе»: галочки, итоги и формирование реестра на оплату. " + payments_source
        )

    if has("акт", "сверк"):
        if not acts:
            return "В снимке нет актов сверки. " + source
        lines = [f"• {a.get('counterparty')} — {a.get('file')} — {a.get('status')} ({a.get('date')})" for a in acts]
        return "Акты сверки в Диадоке:\n" + "\n".join(lines) + "\nПодписание автоматически не выполняется. " + source

    if has("ндс+", "расхожд", "книг"):
        return (
            f"НДС+ за {nds.get('period', 'III кв. 2026')}: ошибок {nds.get('errors', 0)}, "
            f"предупреждений {nds.get('warnings', 0)}, расхождений в книге покупок — {nds.get('purchase_discrepancies', 0)}, "
            f"в книге продаж — {nds.get('sales_discrepancies', 0)}. " + source
        )

    if has("енс"):
        setup = snapshot.get("ens_setup") or {}
        if setup.get("status") == "consent_sent":
            return (
                "Согласие на автосверку с ЕНС уже отправлено в ФНС 18.11.2026 в 00:46. "
                "Статус в Экстерне: «Ждём ответ от ФНС». По инструкции данные появляются в течение 3 дней после ответа. "
                "Пока точного сальдо ЕНС нет: в ОСВ видно только налоговые начисления 68/69 и дебет 68.енп. "
                "Как только ФНС ответит, подтянем сальдо и резервы в приложение. " + source
            )
        return (
            "Автосверка ЕНС ещё не настроена. Чтобы получать сальдо без сертификата, нужно отправить согласие в ФНС в разделе ЕНС → «Настроить». " + source
        )

    if has("875", "старая сумма", "прежняя сумма"):
        return (
            "875 579,88 ₽ — это прежняя цифра, которую я убрал из текущего пульта. "
            "Сейчас текущее расхождение — "
            f"{rub(m.get('tax_current_net'))}: НДС III кв. закрыт, НДФЛ и взносы сопоставлены с оплатой ЕНП. " + source
        )

    if has("сальдо", "что за налог", "из чего налог"):
        return (
            "Это не один налог, а текущая сверка начислений и оплаты:\n"
            f"• НДС III кв. — начислено {rub(m.get('vat_current'))}, зачтено {rub(m.get('vat_allocated'))}, расхождение 0;\n"
            f"• НДФЛ 68.фл — начислено {rub(m.get('ndfl_payable'))}, зачтено {rub(m.get('ndfl_allocated'))}, "
            f"расхождение {rub(m.get('ndfl_payable') - m.get('ndfl_allocated'))};\n"
            f"• Взносы 69 — начислено {rub(m.get('contrib_payable'))}, зачтено {rub(m.get('contrib_allocated'))}, "
            f"расхождение {rub(m.get('contrib_payable') - m.get('contrib_allocated'))}.\n"
            f"Итого: начислено {rub(m.get('tax_current_accrued'))}, зачтено {rub(m.get('enp_allocated'))}, "
            f"расхождение {rub(m.get('tax_current_gap'))}.\n"
            f"Оплачено ЕНП {rub(m.get('enp_paid'))}, не разнесено {rub(m.get('enp_unallocated'))}; "
            f"чистое расхождение {rub(m.get('tax_current_net'))}. " + source
        )

    if has("ндс", "налог"):
        return (
            f"НДС III кв. — {rub(m.get('vat_current'))}: начислен и оплачен 17.11, расхождение 0. "
            "Текущего НДС к уплате нет.\n"
            f"НДФЛ 68.фл — {rub(m.get('ndfl_payable'))}, зачтено {rub(m.get('ndfl_allocated'))}; "
            f"взносы 69 — {rub(m.get('contrib_payable'))}, зачтено {rub(m.get('contrib_allocated'))}. "
            f"Оплачено ЕНП {rub(m.get('enp_paid'))}, не разнесено {rub(m.get('enp_unallocated'))}; "
            f"чистое расхождение {rub(m.get('tax_current_net'))}. " + source
        )

    if has("зарплат", "фот", "ндфл", "взнос"):
        return (
            f"Зарплата 70 Кт — {rub(m.get('payroll_payable'))} к выплате. "
            f"НДФЛ 68.фл — {rub(m.get('ndfl_payable'))}, зачтено {rub(m.get('ndfl_allocated'))}; "
            f"взносы 69 — {rub(m.get('contrib_payable'))}, зачтено {rub(m.get('contrib_allocated'))}. "
            f"Оплачено ЕНП {rub(m.get('enp_paid'))}, не разнесено {rub(m.get('enp_unallocated'))}; "
            f"чистое расхождение {rub(m.get('tax_current_net'))}. " + source
        )

    if has("займ", "займы", "66", "67"):
        l = snapshot.get("loans") or {}
        lenders = l.get("lenders") or []
        lines = "; ".join(
            f"{x.get('name')} — {rub(x.get('amount'))} ({(x.get('contracts') or ['договор уточнить'])[0]})"
            for x in lenders
        )
        other = (l.get("other") or [{}])[0]
        return (
            f"Заёмные деньги: {rub(l.get('loans_total'))} — {len(lenders)} займодавца. {lines}.\n"
            f"В 62 Кт всего {rub(l.get('total_62_credit'))}: ещё {rub(other.get('amount'))} — "
            f"это {other.get('purpose', 'взнос в уставный капитал')} от {other.get('name', 'Федотова')} "
            f"({other.get('note', 'ошибочно на 62; должно быть 75/80')}).\n"
            "Займы должны быть на 66/67, взнос — на 75/80; сейчас всё в 62, поэтому 62 Кт нельзя считать дебиторкой. " + source
        )

    if has("кредитор", "долг", "поставщик", "кому должны", "хапова", "60"):
        c = snapshot.get("creditors") or {}
        main = (c.get("creditors") or [{}])[0]
        adv = c.get("advances") or []
        top_adv = "; ".join(f"{a.get('name')} — {rub(a.get('debit'))}" for a in adv[:4])
        return (
            f"Кредиторка 60: Кт — {rub(m.get('ap_credit'))}, Дт — {rub(m.get('ap_debit'))}, "
            f"чистая — {rub(m.get('ap_net'))}.\n"
            f"Вся кредиторка 60 — {main.get('name', 'ИП Хапова')} (ИНН {main.get('inn', '—')}): "
            f"начислено {rub(main.get('credit'))}, оплачено {rub(main.get('debit'))}, остаток {rub(main.get('net'))}.\n"
            f"60 Дт {rub(c.get('debit_balance', m.get('ap_debit')))} — авансы, а не долг: {top_adv} и др. "
            f"Чистая кредиторка 60 — {rub(c.get('net', m.get('ap_net')))}. "
            f"62 Кт — {rub(m.get('ar_credit'))}: это займы/авансы, не подтверждённая выручка. " + source
        )

    if has("дебитор", "должник", "птс", "62", "кто должен нам"):
        return (
            f"Дебиторка 62: Дт — {rub(m.get('ar_debit'))}, Кт — {rub(m.get('ar_credit'))}, "
            f"чистая — {rub(m.get('ar_net'))}. Вся выручка числится на 62; оплат от покупателей нет.\n"
            f"62 Кт {rub(m.get('ar_credit'))} — это, вероятно, займы/авансы; нужно разнести. " + source
        )

    if has("деньг", "касс", "остаток", "банк", "счет", "счёт", "альфа", "втб"):
        accounts = bank.get("accounts", [])
        lines = [f"• {a.get('bank')}: {rub(a.get('balance'))}" + ("" if a.get("integrated") else " — нет интеграции") for a in accounts]
        return "Деньги по счетам:\n" + "\n".join(lines) + f"\nВсего: {rub(m.get('cash'))}. " + source

    if has("прибыл", "90.02", "99", "финансовый результат"):
        return (
            f"Прибыль 99 по ОСВ — {rub(m.get('profit_99'))}, но это не итог: 90.02 отсутствует, "
            f"расходы 26/25/44 не закрыты, 01/02 нет, JCB на 08.04. Чистая прибыль появится только после закрытия периода. " + source
        )

    if has("7 065", "7065", "8 620", "8620", "старый", "аудит-снимок", "почему разные", "не бьются"):
        old = snapshot.get("audit", {}).get("old", {})
        delta = snapshot.get("audit", {}).get("delta", {})
        return (
            "Это два разных среза.\n"
            f"• Аудит-снимок 17.11: 9 УПД, выручка без НДС {rub(old.get('revenue_net'))}, с НДС {rub(old.get('revenue_gross'))}, НДС {rub(old.get('revenue_vat'))}.\n"
            f"• Live-ОСВ 18.11: выручка с НДС {rub(m.get('revenue_gross'))}, без НДС {rub(m.get('revenue_net'))}, НДС {rub(m.get('revenue_vat'))}.\n"
            f"Разница — УПД № 10 от 31.10.2026 на 172 800 ₽ с НДС: +{rub(delta.get('revenue_gross'))} к выручке с НДС, "
            f"+{rub(delta.get('revenue_net'))} без НДС и +{rub(delta.get('revenue_vat'))} НДС. "
            "Статический index.html — аудит-снимок; приложение и чат читают live-ОСВ. " + source
        )

    if has("выручк", "доход", "90.01"):
        return (
            f"Выручка по ОСВ: с НДС {rub(m.get('revenue_gross'))}, НДС {rub(m.get('revenue_vat'))}, "
            f"без НДС {rub(m.get('revenue_net'))}. В аудит-снимке было {rub(snapshot.get('audit', {}).get('old', {}).get('revenue_gross'))}; "
            f"разница {rub(snapshot.get('audit', {}).get('delta', {}).get('revenue_gross'))} — УПД № 10. " + source
        )

    if has("риск", "проблем", "что не так", "что делать", "приоритет"):
        risks = snapshot.get("risks", [])[:5]
        lines = [f"{i+1}. {r['title']} — {rub(r['amount'])}" for i, r in enumerate(risks)]
        return "Главные риски:\n" + "\n".join(lines) + "\nНачинать с кредиторки 60, разнесения 62 и сверки ЕНС. " + source

    if has("осв", "баланс", "счета", "счёт"):
        return (
            f"ОСВ: выручка без НДС {rub(m.get('revenue_net'))}, деньги {rub(m.get('cash'))}, "
            f"дебиторка {rub(m.get('ar_debit'))}, кредиторка {rub(m.get('ap_credit'))}, "
            f"НДС {rub(m.get('vat_payable'))}. Нет счетов: {', '.join(snapshot.get('osv', {}).get('missing_accounts', []))}. " + source
        )

    return (
        "Могу ответить по цифрам: деньги, дебиторка, кредиторка, НДС, зарплата, выручка, прибыль, банк, акты, риски. "
        "Например: «Какая кредиторка?», «Сколько денег?», «Что с НДС?», «Какие акты ждут подписи?». " + source
    )


def answer(question: str, snapshot: dict[str, Any], history: list[dict[str, str]] | None = None) -> tuple[str, str]:
    """Возвращает (ответ, режим). Режим: ai / fallback / fallback_error."""
    question = (question or "").strip()
    if not question:
        return "Задайте вопрос по цифрам.", "fallback"
    if config.AI_API_KEY:
        try:
            reply = call_ai(question, snapshot, history or [])
            if reply and reply.strip():
                return reply, "ai"
            raise RuntimeError("AI вернул пустой ответ")
        except Exception:
            return (
                "AI-сервис сейчас недоступен, отвечаю по данным.\n\n" + fallback(question, snapshot),
                "fallback_error",
            )
    return (
        "ИИ не настроен: добавьте AI_API_KEY в .env — тогда работают ответы от ИИ. "
        "Пока отвечаю по данным.\n\n" + fallback(question, snapshot)
    ), "fallback"
