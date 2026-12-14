"""Export documented machine P&L figures without personnel data."""
import hashlib
import json
import re
from pathlib import Path

FIELDS = ("name", "plate", "hours", "revenue_net", "fot", "fuel", "fuel_status", "repair", "ownership",
          "ownership_kind", "direct", "margin", "margin_pct", "margin_per_hour")


def collect(folder):
    periods = {}
    for file in sorted(folder.glob("upravlenka-????-??.json")):
        if not re.fullmatch(r"upravlenka-\d{4}-(0[1-9]|1[0-2])\.json", file.name):
            continue
        doc = json.loads(file.read_text())
        meta = doc["meta"]
        if meta["inn"] != "9734027066":
            raise ValueError("Организация не совпала")
        period = file.stem[-7:]
        machines = {r["plate"].split()[0]: {k: r[k] for k in FIELDS if k in r} for r in doc["machines"]}
        periods[period] = dict(machines=machines, as_of=meta["as_of"], note=meta["note"],
                               source=meta["source"], revision=meta["revision"])
    return periods


def sync(token):
    from refresh_finance import post
    rows = collect(Path.home()/"ai-rezultat/Дашборд/data")
    if not rows:
        return
    stamp = Path.home()/"Library/Application Support/airezultat-air/fleet.sha256"
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    if stamp.exists() and stamp.read_text() == digest:
        return
    receipt = post("ingest", token, {"files": {"fleet.json": rows}})
    if not receipt.get("ok") or receipt.get("files") != ["fleet.json"]:
        raise RuntimeError("Приём регистра техники не подтверждён")
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(digest)
    print("Периоды", sorted(rows), "принятые файлы", receipt["files"])


if __name__ == "__main__":
    sync((Path.home()/".config/finresultat/ingest.token").read_text().strip())
