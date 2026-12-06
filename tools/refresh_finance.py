"""Run on the collector Mac with its existing Контур session.

Install once with the collector environment's Python:
  python refresh_finance.py --install --root /path/to/Дашборд --token-file /path/to/private-token
The token file contains the existing ingest token and must be readable only by its owner.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPRedirectHandler, Request

MSK = timezone(timedelta(hours=3))
LABEL = "ru.airezultat.finance-refresh"
COLLECTORS = {"kontur_osv.py": "osv.json", "kontur_bank.py": "bank_operations.json"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def collect(root, script, name):
    file = root / "data/live" / name
    previous = file.stat().st_mtime_ns if file.exists() else None
    subprocess.run([sys.executable, str(root / "collector" / script)], cwd=root,
                   env={**os.environ, "APP_DATA": str(file.parent)}, check=True,
                   timeout=150, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if file.stat().st_mtime_ns == previous:
        raise ValueError("сборщик не записал новый снимок")
    snapshot = json.loads(file.read_text())
    stamp = datetime.fromisoformat(snapshot["synced_at"].replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    now = datetime.now(MSK)
    if stamp.astimezone(MSK).date() != now.date() or stamp > now:
        raise ValueError("дата сбора не соответствует текущей дате")
    return snapshot


DETAIL_FILES = ("creditors.json", "debtors.json", "loans.json")


def read_detail(root, name):
    snapshot = json.loads((root / "data/live" / name).read_text())
    now = datetime.now(MSK)
    for field in (snapshot.get("synced_at"), snapshot.get("report_through") or snapshot.get("as_of")):
        if not isinstance(field, str):
            raise ValueError("нет даты источника")
        stamp = datetime.fromisoformat(field.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=MSK if len(field) == 10 else timezone.utc)
        if stamp > now or stamp.astimezone(MSK).date() != now.date():
            raise ValueError("расшифровка не за сегодня")
    return snapshot


def refresh(root, token):
    package = {}
    for script, name in COLLECTORS.items():
        try:
            package[name] = collect(root, script, name)
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            print(f"{name}: сбор не подтверждён ({type(exc).__name__})", file=sys.stderr)
    for name in DETAIL_FILES:
        try:
            package[name] = read_detail(root, name)
        except (OSError, ValueError, AttributeError) as exc:
            print(f"{name}: нет подтверждённой выгрузки за сегодня ({type(exc).__name__})", file=sys.stderr)
    if package:
        receipt = post("ingest", token, {"files": package})
        if receipt.get("ok") is not True or set(receipt.get("files", [])) != set(package):
            raise ValueError("сервер не подтвердил принятые файлы")
        print(datetime.now(MSK).isoformat(), "Принято:", ", ".join(package))
    return list(package)


def post(path, token, payload):
    req = Request("https://airezultat.ru/api/" + path, data=json.dumps(payload).encode(),
                  headers={"Content-Type": "application/json", "X-Ingest-Token": token})
    with build_opener(NoRedirect()).open(req, timeout=60) as response:
        return json.load(response)


def poll(root, token):
    marker = root / "data/live/.finance-last-run"
    try:
        due = time.time() - marker.stat().st_mtime >= 900
    except FileNotFoundError:
        due = True
    try:
        claim = post("sync/claim", token, {})
    except (OSError, ValueError):
        if not due:
            raise
        claim = {}
    if not claim.get("job") and not due:
        return 0
    files = []
    try:
        files = refresh(root, token)
        if files:
            marker.touch()
    finally:
        if claim.get("job"):
            post("sync/result", token, {"job": claim["job"], "lease": claim["lease"], "files": files})
    return 0 if len(files) == len(COLLECTORS) + len(DETAIL_FILES) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--poll", action="store_true")
    args = parser.parse_args()
    root, credential = args.root.resolve(), args.token_file.resolve()
    if credential.stat().st_mode & 0o077 or credential.stat().st_uid != os.getuid():
        parser.error("у файла токена должны быть права 0600 или 0400 и текущий владелец")
    token = credential.read_text().strip()
    if not token or not all((root / "collector" / s).is_file() for s in COLLECTORS):
        parser.error("проверьте токен и каталог с обоими сборщиками")
    if not args.install:
        if args.poll:
            return poll(root, token)
        return 0 if len(refresh(root, token)) == len(COLLECTORS) + len(DETAIL_FILES) else 1
    if sys.platform != "darwin":
        parser.error("установка расписания выполняется на Mac со сборщиками")
    plist = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    log = Path.home() / "Library/Logs" / (LABEL + ".log")
    plist.parent.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    config = dict(Label=LABEL, ProgramArguments=[sys.executable, str(Path(__file__).resolve()),
                  "--root", str(root), "--token-file", str(credential), "--poll"], StartInterval=60,
                  RunAtLoad=True, StandardOutPath=str(log), StandardErrorPath=str(log))
    temporary = plist.with_suffix(".new")
    temporary.write_bytes(plistlib.dumps(config))
    temporary.replace(plist)
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], capture_output=True)
    subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except HTTPError as exc:
        sys.exit(f"Передача не подтверждена: HTTP {exc.code}")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Обновление не подтверждено ({type(exc).__name__})")
