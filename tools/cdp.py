#!/usr/bin/env python3
"""Minimal CDP client (stdlib only) for the DSH-Kontur-Browser on port 9224.

Usage:
  python3 tools/cdp.py targets
  python3 tools/cdp.py eval '<js>' [--target SUBSTR] [--await] [--json]
  python3 tools/cdp.py shot OUT.png [--target SUBSTR] [--full]
  python3 tools/cdp.py nav URL [--target SUBSTR]
"""
import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import sys
import time
import urllib.request

HOST = "127.0.0.1"
PORT = int(os.environ.get("CDP_PORT", "9224"))


def http_json(path):
    with urllib.request.urlopen("http://%s:%d%s" % (HOST, PORT, path), timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


class WS:
    def __init__(self, url, timeout=60):
        assert url.startswith("ws://")
        rest = url[5:]
        hostport, path = rest.split("/", 1)
        path = "/" + path
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            "GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
            "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n" % (path, hostport, key)
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        if b"101" not in head.split(b"\r\n")[0]:
            raise RuntimeError("handshake failed: %r" % head[:200])
        self.msgid = 0
        self.pending = {}

    def _recv_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv_frame(self):
        h = self._recv_exact(2)
        fin = h[0] & 0x80
        opcode = h[0] & 0x0F
        masked = h[1] & 0x80
        ln = h[1] & 0x7F
        if ln == 126:
            ln = struct.unpack(">H", self._recv_exact(2))[0]
        elif ln == 127:
            ln = struct.unpack(">Q", self._recv_exact(8))[0]
        mask = self._recv_exact(4) if masked else None
        data = self._recv_exact(ln) if ln else b""
        if mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return fin, opcode, data

    def send_frame(self, opcode, data):
        mask = os.urandom(4)
        n = len(data)
        if n < 126:
            hdr = struct.pack(">BB", 0x80 | opcode, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack(">BBH", 0x80 | opcode, 0x80 | 126, n)
        else:
            hdr = struct.pack(">BBQ", 0x80 | opcode, 0x80 | 127, n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(hdr + mask + masked)

    def send_text(self, text):
        self.send_frame(0x1, text.encode("utf-8"))

    def recv_message(self):
        chunks = []
        while True:
            fin, opcode, data = self.recv_frame()
            if opcode == 0x9:  # ping
                self.send_frame(0xA, data)
                continue
            if opcode == 0x8:
                raise ConnectionError("ws closed")
            chunks.append(data)
            if fin:
                break
        return b"".join(chunks).decode("utf-8")

    def call(self, method, params=None, timeout=120):
        self.msgid += 1
        mid = self.msgid
        self.send_text(json.dumps({"id": mid, "method": method, "params": params or {}}))
        end = time.time() + timeout
        while time.time() < end:
            msg = json.loads(self.recv_message())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError("%s -> %s" % (method, msg["error"]))
                return msg.get("result", {})
            # ignore events
        raise TimeoutError(method)

    def close(self):
        try:
            self.send_frame(0x8, b"")
        except Exception:
            pass
        self.sock.close()


def pick_target(substr=""):
    targets = http_json("/json/list")
    pages = [t for t in targets if t.get("type") == "page"]
    if substr == "evrika":
        pages = [t for t in pages if t["url"].startswith("https://evrika.kontur.ru/IB/") and "Контур" in t.get("title", "")]
        pages.sort(key=lambda t: not t["url"].startswith("https://evrika.kontur.ru/IB/Analysis"))
    if substr:
        # exact/prefix target id first (multi-tab friendly)
        for t in pages:
            if t.get("id", "").lower().startswith(substr.lower()):
                return t
        for t in pages:
            if substr.lower() in (t.get("url", "") + " " + t.get("title", "")).lower():
                return t
        raise SystemExit("no page matching %r. pages: %s" % (substr, [p.get("title") for p in pages]))
    # prefer a kontur page
    for t in pages:
        if "kontur" in t.get("url", ""):
            return t
    return pages[0]


def connect(substr=""):
    t = pick_target(substr)
    ws = WS(t["webSocketDebuggerUrl"])
    return ws, t


def evaluate(ws, expr, await_promise=True):
    r = ws.call(
        "Runtime.evaluate",
        {
            "expression": expr,
            "awaitPromise": await_promise,
            "returnByValue": True,
            "userGesture": True,
        },
    )
    res = r.get("result", {})
    if r.get("exceptionDetails"):
        raise RuntimeError(json.dumps(r["exceptionDetails"], ensure_ascii=False)[:2000])
    return res.get("value")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]
    args = sys.argv[2:]
    target = ""
    if "--target" in args:
        i = args.index("--target")
        target = args[i + 1]
        del args[i : i + 2]
    if cmd == "targets":
        for t in http_json("/json/list"):
            if t.get("type") == "page":
                print(t["title"], "|", t["url"][:140], "|", t["id"])
        return
    ws, t = connect(target)
    try:
        if cmd == "eval":
            js = args[0]
            await_promise = "--await" in args
            val = evaluate(ws, js, await_promise=await_promise)
            print(json.dumps(val, ensure_ascii=False, indent=2) if "--json" in args else val)
        elif cmd == "shot":
            out = args[0]
            full = "--full" in args
            params = {"format": "png"}
            if full:
                params["captureBeyondViewport"] = True
                m = ws.call("Page.getLayoutMetrics")
                css = m.get("cssContentSize") or m.get("contentSize")
                params["clip"] = {
                    "x": 0, "y": 0, "width": css["width"],
                    "height": css["height"], "scale": 1,
                }
            r = ws.call("Page.captureScreenshot", params)
            with open(out, "wb") as f:
                f.write(base64.b64decode(r["data"]))
            print("saved", out, os.path.getsize(out))
        elif cmd == "nav":
            url = args[0]
            ws.call("Page.navigate", {"url": url})
            print("navigated", url)
        else:
            print(__doc__)
    finally:
        ws.close()


if __name__ == "__main__":
    main()
