#!/usr/bin/env python3
"""Безопасный исполнитель очереди платежей.

По умолчанию — ТОЛЬКО dry-run: проверяет очередь, готовит план, пишет
отчёт, но не подписывает, не отправляет и не отмечает оплату.

Живой режим требует отдельного защищённого адаптера Альфа-Бизнес + УКЭП;
в этом репозитории его нет, поэтому --live всегда отказывает.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def token() -> str:
    env = _env(ROOT / "app" / ".env")
    return (os.environ.get("INGEST_TOKEN") or env.get("INGEST_TOKEN") or "").strip()


def base_url() -> str:
    env = _env(ROOT / "app" / ".env")
    return (os.environ.get("FINRESULTAT_URL") or env.get("FINRESULTAT_URL") or "https://"<SERVER_IP>".sslip.io").rstrip("/")


def fetch_queue() -> dict:
    req = urllib.request.Request(
        base_url() + "/api/pay-queue",
        headers={"X-Ingest-Token": token(), "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def validate(item: dict) -> list[str]:
    problems: list[str] = []
    if item.get("register_status") != "approved":
        problems.append("реестр не согласован")
    if not item.get("register_number"):
        problems.append("нет номера реестра")
    if float(item.get("amount") or 0) <= 0:
        problems.append("сумма <= 0")
    if not item.get("counterparty"):
        problems.append("нет получателя")
    if not item.get("purpose"):
        problems.append("нет назначения")
    if item.get("pay_status") not in {"queued", "in_progress"}:
        problems.append("не в очереди")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="запрещено: нет защищённого банковского адаптера")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    if args.live:
        print("LIVE PAYMENT REFUSED: нет защищённого адаптера Альфа-Бизнес + УКЭП. "
              "Платежи не подписаны и не отправлены.", file=sys.stderr)
        return 2
    if not token():
        print("Нет INGEST_TOKEN в окружении/ app/.env", file=sys.stderr)
        return 2
    try:
        q = fetch_queue()
    except Exception as exc:  # noqa: BLE001
        print(f"Очередь недоступна: {exc}", file=sys.stderr)
        return 1
    plans = []
    for item in q.get("items") or []:
        problems = validate(item)
        plans.append({
            "id": item.get("id"), "number": item.get("number"),
            "register": item.get("register_number"), "amount": item.get("amount"),
            "counterparty": item.get("counterparty"), "purpose": item.get("purpose"),
            "project": item.get("project"), "article": item.get("expense_article"),
            "status": "ready_for_bank" if not problems else "blocked",
            "problems": problems,
        })
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": "dry-run",
        "bank_executor_ready": False,
        "queue_count": len(plans),
        "ready": sum(1 for p in plans if p["status"] == "ready_for_bank"),
        "blocked": sum(1 for p in plans if p["status"] == "blocked"),
        "items": plans,
    }
    dest = Path(args.out) if args.out else ROOT / "data" / "live" / "payment_executor_dryrun.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"dry-run: очередь {out['queue_count']}, готово {out['ready']}, заблокировано {out['blocked']}")
    print(f"план: {dest}")
    print("Ничего не подписано, не отправлено, не отмечено оплаченным.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
