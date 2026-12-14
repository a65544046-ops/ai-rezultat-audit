#!/usr/bin/env python3
"""Отправка live-снимков с Mac на сервер приложения.

На сервере должен быть задан INGEST_TOKEN, а в окружении Mac — тот же
FIN_INGEST_TOKEN. Скрипт не содержит секретов и не печатает токен.

Пример:
    FIN_INGEST_TOKEN=... python3 collector/push_to_server.py \
        --url https://finance.example.ru
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "data" / "live"
FILES = [
    "osv.json", "osv-raw.json", "context.json", "documents.json",
    "creditors.json", "loans.json", "bank_operations.json",
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True, help="https://finance.example.ru")
    parser.add_argument("--token", default=os.environ.get("FIN_INGEST_TOKEN", ""))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--data-dir", default=os.environ.get("FIN_DATA_DIR", str(LIVE)))
    parser.add_argument("--only", nargs="+", choices=FILES)
    args = parser.parse_args()
    if not args.token:
        print("Нет FIN_INGEST_TOKEN / --token", file=sys.stderr)
        raise SystemExit(2)
    payload = {}
    data_dir = Path(args.data_dir)
    for name in args.only or FILES:
        path = data_dir / name
        if not path.exists():
            print("пропуск: " + name)
            continue
        try:
            payload[name] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"ошибка {name}: {exc}", file=sys.stderr)
            raise SystemExit(1)
    if not payload:
        print("Нет данных для отправки", file=sys.stderr)
        raise SystemExit(1)
    print("Файлы:", ", ".join(payload))
    if args.dry_run:
        return
    req = urllib.request.Request(
        args.url.rstrip("/") + "/api/ingest",
        data=json.dumps({"files": payload}, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "X-Ingest-Token": args.token},
    )
    # curl использует системный TLS и не зависит от LibreSSL в старом Python.
    try:
        proc = subprocess.run(
            ["curl", "-sS", "--max-time", "90", "-X", "POST",
             "-H", "Content-Type: application/json",
             "-H", "X-Ingest-Token: " + args.token,
             "--data-binary", "@-", req.full_url],
            input=json.dumps({"files": payload}, ensure_ascii=False).encode("utf-8"),
            capture_output=True, timeout=100,
        )
        if proc.returncode == 0:
            print("HTTP OK: " + proc.stdout.decode("utf-8", errors="replace")[:500])
            return
        print("curl: " + proc.stderr.decode("utf-8", errors="replace")[:800], file=sys.stderr)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print("curl fallback: " + str(exc), file=sys.stderr)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read().decode("utf-8")
            print(f"HTTP {resp.status}: {body[:500]}")
    except urllib.error.HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:800]}", file=sys.stderr)
        raise SystemExit(1)
    except urllib.error.URLError as exc:
        print(f"Ошибка сети: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
