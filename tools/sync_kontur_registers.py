"""Scheduled office collection, or stale-source recovery from the Air."""
import argparse
from pathlib import Path
import subprocess
import sys

from refresh_finance import post


def refresh_due(token, standby=False):
    sources = {"sections": "kontur_sections.py"}
    mode = "standby" if standby else "office"
    result = post("kontur/due/" + mode, token, {})
    for name in (name for name in result["due"] if name in sources):
        script = Path(__file__).with_name(sources[name])
        subprocess.run([sys.executable, str(script), "--push"], check=True, timeout=600)
    if standby:
        from fleet_snapshot import sync
        sync(token)
        from management_reports import sync as sync_reports
        sync_reports(token)
    print(mode, "·", ", ".join(result["due"]) or "снимки актуальны")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--standby", action="store_true")
    args = parser.parse_args()
    refresh_due((Path.home() / ".config/finresultat/ingest.token").read_text().strip(), args.standby)
