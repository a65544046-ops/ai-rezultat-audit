"""Claim or complete an owner-requested mail task. Results are supplied on stdin."""
import argparse
import json
from pathlib import Path
import sys

from refresh_finance import post

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["claim", "result"])
    p.add_argument("--id", type=int)
    p.add_argument("--lease")
    args = p.parse_args()
    token = (Path.home()/".config/finresultat/ingest.token").read_text().strip()
    payload = {} if args.action == "claim" else dict(id=args.id, lease=args.lease, result=sys.stdin.read().strip())
    print(json.dumps(post("mail-work/"+args.action, token, payload), ensure_ascii=False))
