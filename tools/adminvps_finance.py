"""One Linux collection cycle. Default is local verification without upload."""
import argparse
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import refresh_finance as finance

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "collector"))
from kontur_osv import DEFAULT_ORG


def verify(package):
    expected = set(finance.COLLECTORS.values()) | set(finance.DETAIL_FILES)
    if set(package) != expected:
        raise ValueError("incomplete collection")
    today = datetime.now(finance.MSK).date().isoformat()
    for name, record in package.items():
        end = (record.get("period") or {}).get("to") or record.get("report_through")
        if record.get("org_id") != DEFAULT_ORG or str(end)[:10] != today:
            raise ValueError("wrong organisation or reporting period")
    bank = package["bank_operations.json"]
    if not isinstance(bank.get("items"), list) or not bank["items"] or bank.get("count") != len(bank["items"]):
        raise ValueError("empty or inconsistent bank register")


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    os.environ["PYTHONPATH"] = str(ROOT / "tools")
    os.environ["FIN_COLLECTOR_DIR"] = str(ROOT / "collector")
    os.environ["FIN_CDP_PORT"] = os.environ.get("CDP_PORT", "9224")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        (root / "data/live").mkdir(parents=True)
        package = finance.collect_package(root)
        verify(package)
        print("ОСВ, 60, 62 и банковский реестр получены. Операций:", package["bank_operations.json"]["count"])
        if args.publish:
            credential = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "ingest"
            token = credential.read_text().strip()
            if not token:
                raise ValueError("empty token")
            receipt = finance.post("ingest", token, {"files": package})
            if receipt.get("ok") is not True or set(receipt.get("files", [])) != set(package):
                raise ValueError("incomplete receipt")
            print("Платформа подтвердила приём четырёх файлов")


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        sys.exit("Обновление не подтверждено: " + type(exc).__name__)
