"""Check the platform before each reserve collection. Installed as a macOS LaunchAgent."""
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile

from refresh_finance import MSK, post, refresh

def main():
    base = Path.home() / "Library/Application Support/airezultat-air"
    token = (Path.home() / ".config/finresultat/ingest.token").read_text().strip()
    due = post("sync/standby", token, {})["due"]
    if not due:
        return
    os.environ.update(FIN_STANDBY="1", FIN_COLLECTOR_DIR=str(base / "collector"),
                      PYTHONPATH=str(base / "tools"), CDP_PORT="9333", FIN_CDP_PORT="9333")
    with tempfile.TemporaryDirectory(dir=base) as directory:
        run = Path(directory)
        (run / "data/live").mkdir(parents=True)
        files = refresh(run, token)
        if files:
            receipt = json.loads((run / "platform-receipt.json").read_text())
            receipt["received_at"] = datetime.now(MSK).isoformat()
            receipt["origin"] = "Air · launchd"
            receipt["osv_rows"] = json.loads((run / "data/live/osv.json").read_text())["row_count"] if "osv.json" in files else None
            path = base / "scheduled-receipt.json"
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(receipt, indent=2, ensure_ascii=False))
            temp.replace(path)
        if post("sync/standby", token, {})["due"]:
            raise SystemExit("Резервная выгрузка не закрыла все просроченные источники")

if __name__ == "__main__":
    os.umask(0o077)
    main()
