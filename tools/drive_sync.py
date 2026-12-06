#!/usr/bin/env python3
"""Google Drive sync over CDP: list folder, upload files via DOM.setFileInputFiles, verify by name+size.

Usage:
  python3 tools/drive_sync.py list <folderId> [--target 8hex]
  python3 tools/drive_sync.py upload <folderId> <file1,file2,...> [--target 8hex] [--timeout 180]
  python3 tools/drive_sync.py mkdir <parentFolderId> <name> [--target 8hex]

Verification: folder listing is parsed from Drive SPA embedded data (_DRIVE_ivd),
which contains for each item: id, name, mimeType and size (bytes). A file is
confirmed only if name matches exactly and size matches local bytes.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp import WS, pick_target, evaluate  # noqa: E402

IVD_JS = r'''(async () => {
  const r = await fetch('/drive/folders/{folder}', {credentials:'include'});
  const t = await r.text();
  const m = t.match(/_DRIVE_ivd'\] = '([\s\S]*?)';/);
  if (!m) return JSON.stringify({error:'no _DRIVE_ivd'});
  const json = m[1].replace(/\\x([0-9a-fA-F]{2})/g, (_,h)=>String.fromCharCode(parseInt(h,16)));
  const arr = JSON.parse(json);
  const out = [];
  const walk = (node) => {
    if (!Array.isArray(node)) return;
    if (node.length >= 4 && typeof node[0] === 'string' && Array.isArray(node[1]) &&
        typeof node[2] === 'string' && typeof node[3] === 'string' && node[3].includes('/')) {
      out.push({id: node[0], name: node[2], mime: node[3], size: node[13] || 0});
      return;
    }
    for (const x of node) walk(x);
  };
  walk(arr);
  return JSON.stringify({items: out});
})()'''

CLICK_JS = r'''(sel) => { ... }'''  # placeholder, not used

CREATE_JS = r'''(() => {
  const inView = (r) => r.width > 10 && r.height > 10 && r.x >= 0 && r.y >= 0 &&
      r.x + r.width <= window.innerWidth + 2 && r.y + r.height <= window.innerHeight + 2;
  const bs = [...document.querySelectorAll('[role=button]')].filter(e => (e.getAttribute('aria-label')||'').trim() === 'Создать');
  const vis = bs.map(e => ({e, r: e.getBoundingClientRect()})).filter(x => e_ok(x.e) && inView(x.r));
  function e_ok(e) { return !!e.offsetParent && (!e.checkVisibility || e.checkVisibility()); }
  if (!vis.length) return JSON.stringify({error:'no visible Создать'});
  const r = vis[0].r;
  return JSON.stringify({x: Math.round(r.x + r.width/2), y: Math.round(r.y + r.height/2)});
})()'''

MENU_JS = r'''((text) => {
  const inView = (r) => r.width > 10 && r.height > 10 && r.x >= 0 && r.y >= 0 &&
      r.x + r.width <= window.innerWidth + 2 && r.y + r.height <= window.innerHeight + 2;
  const els = [...document.querySelectorAll('[role=menuitem]')];
  for (const e of els) {
    if (!e.offsetParent) continue;
    if (e.checkVisibility && !e.checkVisibility()) continue;
    const t = (e.textContent || '').trim();
    if (!t.startsWith(text)) continue;
    const r = e.getBoundingClientRect();
    if (!inView(r)) continue;
    return JSON.stringify({x: Math.round(r.x + r.width/2), y: Math.round(r.y + r.height/2)});
  }
  return '';
})'''

INPUT_JS = r'''(() => {
  const a = document.querySelectorAll('input[type=file]');
  if (!a.length) return null;
  return a[a.length-1];
})()'''


class Drive:
    def __init__(self, target):
        t = pick_target(target)
        self.ws = WS(t["webSocketDebuggerUrl"], timeout=180)

    def close(self):
        self.ws.close()

    def js(self, expr, await_promise=True):
        return evaluate(self.ws, expr, await_promise=await_promise)

    def click(self, x, y):
        for typ in ("mousePressed", "mouseReleased"):
            self.ws.call("Input.dispatchMouseEvent", {
                "type": typ, "x": x, "y": y, "button": "left", "clickCount": 1})

    def navigate(self, url):
        self.ws.call("Page.navigate", {"url": url})

    def list_folder(self, folder):
        raw = self.js(IVD_JS.replace("{folder}", folder))
        data = json.loads(raw) if isinstance(raw, str) else raw
        if "error" in data:
            raise RuntimeError(data["error"])
        return data["items"]

    def wait_ready(self, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            try:
                st = self.js("document.readyState")
                if st == "complete":
                    txt = self.js("document.body ? document.body.innerText.length : 0")
                    if txt and int(txt) > 500:
                        return True
            except Exception:
                pass
            time.sleep(0.7)
        return False

    def menu_pos(self, text):
        raw = self.js("(" + MENU_JS + ")(" + json.dumps(text) + ")")
        return json.loads(raw) if raw else None

    def any_input(self):
        r = self.ws.call("Runtime.evaluate", {
            "expression": INPUT_JS, "returnByValue": False, "userGesture": True})
        return r.get("result", {}).get("objectId")

    def open_upload_input(self, timeout=90):
        """Click Create -> Upload file, return objectId of the file input.

        Tabs can lose focus to other agents' activity; every click is preceded
        by Page.bringToFront and the whole sequence is retried.
        """
        deadline = time.time() + timeout
        last_err = None
        while time.time() < deadline:
            try:
                self.ws.call("Page.bringToFront")
                time.sleep(0.6)
                raw = self.js(CREATE_JS)
                pos = json.loads(raw) if raw else {}
                if "x" not in pos:
                    time.sleep(0.5)
                    continue
                self.ws.call("Page.bringToFront")
                self.click(pos["x"], pos["y"])
                mp = None
                mend = time.time() + 5
                while time.time() < mend and not mp:
                    time.sleep(0.45)
                    mp = self.menu_pos("Загрузить файл")
                if not mp:
                    last_err = "menu not opened"
                    continue
                self.ws.call("Page.bringToFront")
                self.click(mp["x"], mp["y"])
                iend = time.time() + 5
                while time.time() < iend:
                    oid = self.any_input()
                    if oid:
                        return oid
                    time.sleep(0.3)
                last_err = "file input did not appear"
            except Exception as e:
                last_err = repr(e)
            time.sleep(1.0)
        raise RuntimeError("could not open upload input: %s" % last_err)

    def set_files(self, object_id, files):
        self.ws.call("DOM.setFileInputFiles", {"files": files, "objectId": object_id})

    def wait_uploaded(self, folder, files, timeout=180):
        """Poll folder listing until every file appears with matching size."""
        want = {os.path.basename(p): os.path.getsize(p) for p in files}
        end = time.time() + timeout
        result = {}
        while time.time() < end:
            try:
                items = self.list_folder(folder)
            except Exception:
                items = []
            by_name = {}
            for it in items:
                by_name.setdefault(it["name"], []).append(it)
            result = {}
            ok = True
            for name, size in want.items():
                cands = by_name.get(name) or []
                good = [c for c in cands if int(c.get("size") or 0) == size]
                if good:
                    result[name] = {"status": "ok", "id": good[0]["id"], "size": int(good[0]["size"]),
                                    "copies": len(cands)}
                elif cands:
                    result[name] = {"status": "size_mismatch", "id": cands[0]["id"],
                                    "size_drive": int(cands[0].get("size") or 0), "size_local": size}
                    ok = False
                else:
                    result[name] = {"status": "missing"}
                    ok = False
            if ok:
                return True, result
            time.sleep(2.0)
        return False, result


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return
    cmd = sys.argv[1]
    target = ""
    timeout = 180
    if "--target" in sys.argv:
        i = sys.argv.index("--target")
        target = sys.argv[i + 1]
        del sys.argv[i:i + 2]
    if "--timeout" in sys.argv:
        i = sys.argv.index("--timeout")
        timeout = int(sys.argv[i + 1])
        del sys.argv[i:i + 2]

    d = Drive(target)
    try:
        if cmd == "list":
            folder = sys.argv[2]
            items = d.list_folder(folder)
            print(json.dumps(items, ensure_ascii=False, indent=1))
        elif cmd == "upload":
            folder = sys.argv[2]
            files = [os.path.abspath(p) for p in sys.argv[3].split(",")]
            before = {it["name"]: it for it in d.list_folder(folder)}
            skip, todo = [], []
            for p in files:
                n = os.path.basename(p)
                if n in before and int(before[n].get("size") or 0) == os.path.getsize(p):
                    skip.append({"name": n, "status": "already_on_drive", "id": before[n]["id"],
                                 "size": int(before[n]["size"])})
                else:
                    todo.append(p)
            if todo:
                d.navigate("https://drive.google.com/drive/folders/%s?hl=ru" % folder)
                d.wait_ready(45)
                time.sleep(1.5)
                oid = d.open_upload_input()
                d.set_files(oid, todo)
            ok, res = d.wait_uploaded(folder, todo, timeout=timeout) if todo else (True, {})
            out = {"folder": folder, "skipped": skip, "uploaded": [], "all_ok": ok}
            for p in todo:
                n = os.path.basename(p)
                r = res.get(n, {"status": "missing"})
                r["name"] = n
                r["size_local"] = os.path.getsize(p)
                if r.get("id"):
                    r["link"] = "https://drive.google.com/file/d/%s/view" % r["id"]
                out["uploaded"].append(r)
            print(json.dumps(out, ensure_ascii=False, indent=1))
        elif cmd == "mkdir":
            parent = sys.argv[2]
            name = sys.argv[3]
            items = d.list_folder(parent)
            hit = [it for it in items if it["name"] == name and it["mime"].endswith("folder")]
            created = hit[0] if hit else None
            last = None
            for attempt in range(8):
                if created:
                    break
                try:
                    d.navigate("https://drive.google.com/drive/folders/%s?hl=ru" % parent)
                    d.wait_ready(45)
                    time.sleep(1.0)
                    d.ws.call("Page.bringToFront")
                    time.sleep(0.5)
                    raw = d.js(CREATE_JS)
                    pos = json.loads(raw) if raw else {}
                    if "x" not in pos:
                        continue
                    d.ws.call("Page.bringToFront")
                    d.click(pos["x"], pos["y"])
                    mp = None
                    mend = time.time() + 5
                    while time.time() < mend and not mp:
                        time.sleep(0.45)
                        mp = d.menu_pos("Новая папка")
                    if not mp:
                        last = "menu not opened"
                        continue
                    d.ws.call("Page.bringToFront")
                    d.click(mp["x"], mp["y"])
                    time.sleep(1.5)
                    # focus dialog input and type
                    r = d.ws.call("Runtime.evaluate", {
                        "expression": "(()=>{const ins=[...document.querySelectorAll('input')].filter(i=>i.offsetParent!==null&&i.type==='text');return ins[ins.length-1]||null})()",
                        "returnByValue": False, "userGesture": True})
                    oid = r.get("result", {}).get("objectId")
                    if not oid:
                        last = "no dialog input"
                        continue
                    d.ws.call("DOM.focus", {"objectId": oid})
                    d.ws.call("Input.insertText", {"text": name})
                    time.sleep(0.6)
                    for typ in ("keyDown", "keyUp"):
                        d.ws.call("Input.dispatchKeyEvent", {
                            "type": typ, "key": "Enter", "code": "Enter",
                            "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})
                    time.sleep(2.5)
                    items = d.list_folder(parent)
                    hit = [it for it in items if it["name"] == name and it["mime"].endswith("folder")]
                    created = hit[0] if hit else None
                    if not created:
                        last = "folder not visible after Enter"
                except Exception as e:
                    last = repr(e)
                time.sleep(1.0)
            print(json.dumps({"created": created, "folder": created["id"] if created else None,
                              "link": "https://drive.google.com/drive/folders/%s" % created["id"] if created else None,
                              "last_error": last}, ensure_ascii=False, indent=1))
        else:
            print(__doc__)
    finally:
        d.close()


if __name__ == "__main__":
    main()
