"""Минимальный клиент Telegram Bot API на стандартной библиотеке.

Без внешних зависимостей: urllib + json. Поддерживает long polling,
отправку/редактирование сообщений, клавиатуры, загрузку и скачивание файлов.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid


class TelegramError(Exception):
    def __init__(self, description, code=None, retry_after=None):
        super().__init__(description)
        self.description = description
        self.code = code
        self.retry_after = retry_after


class Telegram:
    API = "https://api.telegram.org"
    # Bot API не отдаёт ботам файлы больше 20 МБ.
    MAX_DOWNLOAD = 20 * 1024 * 1024

    def __init__(self, token: str, timeout: int = 60):
        self.token = token.strip()
        if not self.token:
            raise TelegramError("Пустой BOT_TOKEN")
        self.timeout = timeout
        self.base = f"{self.API}/bot{self.token}"
        self.file_base = f"{self.API}/file/bot{self.token}"

    # ---------- низкий уровень ----------

    def call(self, method: str, params: dict | None = None, files: dict | None = None,
             timeout: int | None = None) -> object:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        timeout = timeout or self.timeout
        last_error = None
        for attempt in range(4):
            try:
                data, ctype = self._encode(params, files)
                req = urllib.request.Request(
                    f"{self.base}/{method}", data=data,
                    headers={"Content-Type": ctype}, method="POST",
                )
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")
                try:
                    payload = json.loads(body)
                except ValueError:
                    payload = {"ok": False, "description": body[:300]}
                if exc.code == 429:
                    wait = int(payload.get("parameters", {}).get("retry_after", 3))
                    time.sleep(min(wait, 30))
                    last_error = TelegramError(payload.get("description", "429"), 429, wait)
                    continue
                if exc.code >= 500:
                    time.sleep(1.5 * (attempt + 1))
                    last_error = TelegramError(payload.get("description", str(exc)), exc.code)
                    continue
                raise TelegramError(payload.get("description", str(exc)), exc.code)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = TelegramError(f"сеть: {exc}")
                time.sleep(1.5 * (attempt + 1))
                continue
            if not payload.get("ok"):
                raise TelegramError(payload.get("description", "неизвестная ошибка"))
            return payload.get("result")
        raise last_error or TelegramError("не удалось выполнить запрос")

    @staticmethod
    def _encode(params: dict, files: dict | None):
        if not files:
            return json.dumps(params, ensure_ascii=False).encode("utf-8"), "application/json"
        boundary = "----dsh" + uuid.uuid4().hex
        chunks = []
        for key, value in params.items():
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            chunks.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'
                f"{value}\r\n".encode("utf-8")
            )
        for key, (filename, content) in files.items():
            safe_name = filename.replace('"', "_").replace("\r", "_").replace("\n", "_")
            chunks.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; '
                f'filename="{safe_name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode("utf-8")
            )
            chunks.append(content)
            chunks.append(b"\r\n")
        chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
        return b"".join(chunks), f"multipart/form-data; boundary={boundary}"

    # ---------- методы ----------

    def get_me(self) -> dict:
        return self.call("getMe")

    def set_my_commands(self, commands: list[dict]) -> object:
        return self.call("setMyCommands", {"commands": commands})

    def get_updates(self, offset: int | None, timeout: int = 50) -> list:
        return self.call(
            "getUpdates",
            {"offset": offset, "timeout": timeout, "allowed_updates": ["message", "callback_query"]},
            timeout=timeout + 20,
        )

    def send_message(self, chat_id, text, reply_markup=None, reply_to=None,
                     disable_preview: bool = True, thread_id=None) -> dict:
        return self.call("sendMessage", {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": disable_preview,
            "reply_markup": reply_markup,
            "reply_to_message_id": reply_to,
            "message_thread_id": thread_id,
        })

    def edit_message_text(self, chat_id, message_id, text, reply_markup=None) -> object:
        return self.call("editMessageText", {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": reply_markup,
        })

    def answer_callback(self, callback_id, text=None, show_alert: bool = False) -> object:
        return self.call("answerCallbackQuery", {
            "callback_query_id": callback_id,
            "text": text,
            "show_alert": show_alert,
        })

    def send_document(self, chat_id, path: str, caption: str | None = None,
                      reply_to=None, thread_id=None) -> dict:
        with open(path, "rb") as fh:
            content = fh.read()
        return self.call(
            "sendDocument",
            {"chat_id": chat_id, "caption": caption, "reply_to_message_id": reply_to,
             "message_thread_id": thread_id},
            files={"document": (os.path.basename(path), content)},
            timeout=180,
        )

    def delete_message(self, chat_id, message_id) -> object:
        return self.call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})

    def get_file(self, file_id: str) -> dict:
        return self.call("getFile", {"file_id": file_id})

    def download(self, file_id: str, dest_path: str) -> int:
        info = self.get_file(file_id)
        size = info.get("file_size") or 0
        if size > self.MAX_DOWNLOAD:
            raise TelegramError(
                f"файл {size / 1048576:.1f} МБ больше лимита 20 МБ — бот не может его скачать"
            )
        url = f"{self.file_base}/{info['file_path']}"
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        total = 0
        with urllib.request.urlopen(url, timeout=120) as resp, open(dest_path, "wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > self.MAX_DOWNLOAD:
                    out.close()
                    os.remove(dest_path)
                    raise TelegramError("файл больше лимита 20 МБ")
                out.write(chunk)
        return total
