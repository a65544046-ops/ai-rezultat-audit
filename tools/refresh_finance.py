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
    scripts = Path(os.environ.get("FIN_COLLECTOR_DIR", root / "collector"))
    proc = subprocess.run([sys.executable, str(scripts / script)], cwd=root,
                   env={**os.environ, "APP_DATA": str(file.parent), "FIN_DATA_DIR": str(file.parent)}, check=True,
                   timeout=150, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if name == "osv.json":
        for line in proc.stderr.decode("utf-8", errors="replace").splitlines():
            if line.startswith(("Счёт 60: дочерних строк ", "Счёт 62: дочерних строк ")):
                print(line[:500])
    if file.stat().st_mtime_ns == previous:
        raise ValueError("сборщик не записал новый снимок")
    snapshot = json.loads(file.read_text())
    stamp = datetime.fromisoformat(snapshot["synced_at"].replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    now = datetime.now(MSK)
    if stamp.astimezone(MSK).date() != now.date() or stamp > now:
        raise ValueError("дата сбора не соответствует текущей дате")
    if name == "osv.json":
        through = (snapshot.get("period") or {}).get("to")
        if not snapshot.get("accounts") or through != now.date().isoformat():
            raise ValueError("пустая ведомость или неверный конец периода")
        counts = snapshot.get("row_summary") or {}
        print(f"ОСВ по {through}, строк: {snapshot.get('row_count')}, счетов: {counts.get('accounts')}, "
              f"без номера: {counts.get('unnumbered')}, повторы: {counts.get('repeated')}")
    return snapshot


DETAIL_FILES = ("creditors.json", "debtors.json")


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


def collect_package(root):
    package = {}
    for script, name in COLLECTORS.items():
        try:
            package[name] = collect(root, script, name)
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            print(f"{name}: сбор не подтверждён ({type(exc).__name__})", file=sys.stderr)
    detail_script = Path(os.environ.get("FIN_COLLECTOR_DIR", root / "collector")) / "account_details.py"
    detail_started = time.time_ns()
    if "osv.json" in package and detail_script.is_file():
        try:
            subprocess.run([sys.executable, str(detail_script), "--data-dir", str(root / "data/live")],
                           cwd=root, check=True, timeout=100, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"Детализация 60/62: {type(exc).__name__}", file=sys.stderr)
    for name in DETAIL_FILES:
        try:
            path = root / "data/live" / name
            if "osv.json" not in package or path.stat().st_mtime_ns < detail_started:
                continue
            package[name] = read_detail(root, name)
        except (OSError, ValueError, AttributeError) as exc:
            print(f"{name}: нет подтверждённой выгрузки за сегодня ({type(exc).__name__})", file=sys.stderr)
    return package


def refresh(root, token):
    package = collect_package(root)
    if package and os.environ.get("FIN_STANDBY") == "1":
        due = post("sync/standby", token, {})["due"]
        package = {name: value for name, value in package.items() if name in due}
    if package:
        receipt = post("ingest", token, {"files": package})
        if receipt.get("ok") is not True or set(receipt.get("files", [])) != set(package):
            raise ValueError("сервер не подтвердил принятые файлы")
        (root / "platform-receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
        print(datetime.now(MSK).isoformat(), "Принято:", ", ".join(package))
    return list(package)


def post(path, token, payload):
    import tempfile
    if not token.isascii() or any(ord(c) < 33 or c in '"\\' for c in token):
        raise ValueError("неверный формат токена")
    with tempfile.NamedTemporaryFile() as data:
        data.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())
        data.flush()
        args = ["/usr/bin/curl", "--disable", "--fail", "--silent", "--show-error",
                "--connect-timeout", "12", "--max-time", "90", "--config", "-",
                "--header", "Content-Type: application/json", "--data-binary", "@" + data.name,
                "https://airezultat.ru/api/" + path]
        auth = 'header = "X-Ingest-Token: ' + token + '"'
        proc = subprocess.run(args, input=auth, text=True, capture_output=True)
        if proc.returncode == 6 or (proc.returncode == 28 and "resolving timed out" in proc.stderr.lower()):
            # Name resolution failed before transmission. Keep TLS hostname verification.
            args[2:2] = ["--resolve", "airezultat.ru:443:"<SERVER_IP>""]
            proc = subprocess.run(args, input=auth, text=True, capture_output=True)
        proc.check_returncode()
        return json.loads(proc.stdout)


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
            status = poll(root, token)
        else:
            status = 0 if len(refresh(root, token)) == len(COLLECTORS) + len(DETAIL_FILES) else 1
        if os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_NAME") != "mac-dsh":
            from sync_kontur_registers import refresh_due
            refresh_due(token)
        return status
    if sys.platform != "darwin":
        parser.error("установка расписания выполняется на Mac со сборщиками")
    plist = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    log = Path.home() / "Library/Logs" / (LABEL + ".log")
    plist.parent.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    config = dict(Label=LABEL, ProgramArguments=[sys.executable, str(Path(__file__).resolve()),
                  "--root", str(root), "--token-file", str(credential), "--poll"], StartInterval=60,
                  RunAtLoad=True, StandardOutPath=str(log), StandardErrorPath=str(log),
                  EnvironmentVariables={"CDP_PORT": "9333", "FIN_CDP_PORT": "9333"})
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
