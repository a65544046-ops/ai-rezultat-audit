#!/usr/bin/env python3
"""CDP helper for Google Drive uploads via DOM.setFileInputFiles.

Commands:
  js    <target> '<js>'                        evaluate JS, print JSON
  cdp   <target> <method> '<json params>'      raw CDP call, print JSON
  q     <target> <selector>                    querySelector -> nodeId
  setfiles <target> <selector|--objectid ID> <path[,path...]>
  click <target> '<js>'                        click by text helper
"""
import base64
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp import WS, http_json, evaluate, pick_target  # noqa: E402


def out(obj, limit=4000):
    s = json.dumps(obj, ensure_ascii=False, indent=2)
    print(s[:limit])


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]
    target = sys.argv[2]

    # optional --target override not needed; target is positional
    ws, t = None, None
    t = pick_target(target)
    ws = WS(t["webSocketDebuggerUrl"])
    try:
        if cmd == "js":
            js = sys.argv[3]
            val = evaluate(ws, js, await_promise=True)
            out(val)
        elif cmd == "cdp":
            method = sys.argv[3]
            params = json.loads(sys.argv[4]) if len(sys.argv) > 4 else {}
            out(ws.call(method, params))
        elif cmd == "q":
            sel = sys.argv[3]
            doc = ws.call("DOM.getDocument", {"depth": 0})
            q = ws.call("DOM.querySelector", {"nodeId": doc["root"]["nodeId"], "selector": sel})
            out(q)
        elif cmd == "setfiles":
            sel = sys.argv[3]
            files = [os.path.abspath(p) for p in sys.argv[4].split(",")]
            if sel == "--objectid":
                params = {"files": files, "objectId": files and sys.argv[3]}
                raise SystemExit("use nodeId form")
            doc = ws.call("DOM.getDocument", {"depth": 0})
            q = ws.call("DOM.querySelector", {"nodeId": doc["root"]["nodeId"], "selector": sel})
            if not q.get("nodeId"):
                out({"error": "selector not found", "selector": sel})
                return
            ws.call("DOM.setFileInputFiles", {"files": files, "nodeId": q["nodeId"]})
            out({"ok": True, "files": files, "nodeId": q["nodeId"]})
        else:
            print(__doc__)
    finally:
        ws.close()


if __name__ == "__main__":
    main()
