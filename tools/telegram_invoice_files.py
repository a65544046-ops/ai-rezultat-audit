"""Deliver original Telegram invoice files to their existing treasury requests."""
import hashlib
from http.client import HTTPSConnection
import json
import mimetypes
from pathlib import Path
import re
import sqlite3
import uuid

ROOT = Path.home() / "rezultat-bot"
CHAT = "<GROUP_CHAT_ID>"


def source(db, invoice):
    common = (invoice["chat_id"], invoice["thread_id"])
    origin = db.execute("SELECT message_id FROM treasury_source WHERE invoice_id=?", (invoice["id"],)).fetchone()
    sql = "SELECT saved_path, text FROM documents WHERE chat_id=? AND thread_id IS ? AND kind='invoice'"
    if origin:
        rows = db.execute(sql + " AND message_id=?", (*common, origin[0])).fetchall()
    else:
        # Older bot versions replaced the original message id with the bot's reply.
        number, inn = invoice["doc_no"], invoice["inn"]
        if not number or not inn:
            return None
        rows = db.execute(sql + " AND abs(julianday(created_at)-julianday(?))*86400 <= 5",
                          (*common, invoice["created_at"])).fetchall()
        pattern = r"(?<!\d)" + re.escape(number) + r"(?!\d)"
        rows = [r for r in rows if inn in (r["text"] or "") and re.search(pattern, r["text"])]
    if len(rows) != 1 or not rows[0]["saved_path"]:
        return None
    path = (Path.home() / rows[0]["saved_path"]).resolve()
    if (ROOT / "входящие") not in path.parents or not path.is_file():
        return None
    return path


def deliver(invoice_id, path, content, digest):
    boundary = uuid.uuid4().hex
    name = re.sub(r'["\r\n\\]', "_", path.name)
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    headers = (f'--{boundary}\r\nContent-Disposition: form-data; name="note"\r\n\r\nbot:inv:{invoice_id}\r\n'
               f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
               f'Content-Type: {mime}\r\n\r\n')
    body = headers.encode() + content + f'\r\n--{boundary}--\r\n'.encode()
    token = (Path.home() / ".config/finresultat/ingest.token").read_text().strip()
    conn = HTTPSConnection("airezultat.ru", timeout=18)
    try:
        conn.request("POST", "/api/treasury/invoice-upload", body, {
            "Content-Type": "multipart/form-data; boundary=" + boundary, "X-Ingest-Token": token})
        res = conn.getresponse()
        if res.status != 200:
            raise ValueError(f"HTTP {res.status}")
        receipt = json.load(res)
        if not receipt.get("ok") or not receipt.get("invoice_url", "").endswith("/" + digest):
            raise ValueError("нет квитанции с контрольной суммой")
    finally:
        conn.close()


def main():
    with sqlite3.connect(ROOT / "data/bot.db", timeout=10) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS treasury_source(invoice_id INTEGER PRIMARY KEY, message_id INTEGER);
            CREATE TRIGGER IF NOT EXISTS treasury_source_on_insert AFTER INSERT ON invoices
            BEGIN INSERT OR IGNORE INTO treasury_source VALUES(NEW.id, NEW.message_id); END;
            CREATE TABLE IF NOT EXISTS treasury_file_receipts(invoice_id INTEGER, digest TEXT, PRIMARY KEY(invoice_id,digest));
        """)
        rows = db.execute("SELECT * FROM invoices WHERE chat_id=? AND status IN ('pending','approved','paid')", (CHAT,)).fetchall()
        for row in rows:
            try:
                path = source(db, row)
                if not path or not 0 < path.stat().st_size <= 10*1024*1024:
                    continue
                content = path.read_bytes()
                digest = hashlib.sha256(content).hexdigest()
                args = (row["id"], digest)
                if db.execute("SELECT 1 FROM treasury_file_receipts WHERE invoice_id=? AND digest=?", args).fetchone():
                    continue
                deliver(row["id"], path, content, digest)
                db.execute("INSERT OR IGNORE INTO treasury_file_receipts VALUES(?,?)", args)
                db.commit()
                print("Принят файл счёта", row["id"], flush=True)
            except (OSError, ValueError) as exc:
                print("Повтор при следующей проверке", row["id"], str(exc)[:80], flush=True)


if __name__ == "__main__":
    main()
