#!/usr/bin/env python3
"""Capture XHR/fetch JSON responses from a page while performing an action.

Usage:
  python3 tools/netcap.py --target SUBSTR --seconds 8 --out DIR [--js '...']
                          [--filter REGEX]
Saves each matching response body as DIR/NNN.json plus DIR/index.txt lines
"url<TAB>status<TAB>file".
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp import connect, evaluate  # noqa: E402


def main():
    args = sys.argv[1:]
    target = ""
    if "--target" in args:
        i = args.index("--target")
        target = args[i + 1]
        del args[i : i + 2]
    seconds = 8.0
    if "--seconds" in args:
        i = args.index("--seconds")
        seconds = float(args[i + 1])
        del args[i : i + 2]
    out = "."
    if "--out" in args:
        i = args.index("--out")
        out = args[i + 1]
        del args[i : i + 2]
    js = None
    if "--js" in args:
        i = args.index("--js")
        js = args[i + 1]
        del args[i : i + 2]
    filt = re.compile(args[0]) if args else re.compile(r".")

    os.makedirs(out, exist_ok=True)
    ws, t = connect(target)
    print("target:", t.get("title"), t.get("url")[:120])
    ws.call("Network.enable", {"maxTotalBufferSize": 100000000})
    if js:
        try:
            print("js ->", evaluate(ws, js))
        except Exception as e:
            print("js error:", e)

    end = time.time() + seconds
    reqs = []
    index = []
    n = 0
    ws.sock.settimeout(1.0)
    while time.time() < end:
        try:
            msg = json.loads(ws.recv_message())
        except Exception:
            continue
        if msg.get("method") != "Network.responseReceived":
            continue
        p = msg["params"]
        r = p["response"]
        url = r["url"]
        if not filt.search(url):
            continue
        reqs.append((p["requestId"], url, r.get("status"), r.get("mimeType")))
    # fetch bodies after the loop to avoid blocking event flow
    for rid, url, status, mime in reqs:
        n += 1
        fn = os.path.join(out, "%03d.json" % n)
        try:
            body = ws.call("Network.getResponseBody", {"requestId": rid}, timeout=30)
            text = body.get("body", "")
            if body.get("base64Encoded"):
                import base64

                text = base64.b64decode(text).decode("utf-8", "replace")
            with open(fn, "w", encoding="utf-8") as f:
                f.write(text)
            index.append("%s\t%s\t%s\t%s" % (url, status, mime, fn))
        except Exception as e:
            index.append("%s\t%s\t%s\tERROR:%s" % (url, status, mime, e))
    with open(os.path.join(out, "index.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(index))
    print("saved", len(index), "responses to", out)
    for line in index:
        print(line[:200])
    ws.close()


if __name__ == "__main__":
    main()
