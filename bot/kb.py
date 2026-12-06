"""Поиск по базе знаний проекта: промты, контекст, рабочие документы.

Локальный индекс без внешних сервисов. Если задан DEEPSEEK_API_KEY,
найденные фрагменты можно отдать языковой модели для связного ответа.
"""
from __future__ import annotations

import html
import json
import math
import os
import re
import time
import zipfile
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field

TOKEN_RE = re.compile(r"[а-яёa-z0-9]{3,}")
STOPWORDS = set("""
и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по
только ее мне было вот от меня еще нет о из ему теперь когда даже ну вдруг ли
если уже или ни быть был него до вас нибудь опять уж вам ведь там потом себя
ничего ей может они тут где есть надо ней для мы тебя их чем была сам чтоб без
будто чего раз тоже себе под будет ж тогда кто этот того потому этого какой
совсем ним здесь этом один почти мой тем чтобы нее сейчас были куда зачем
сказать всех никогда сегодня можно нужно также этой этот такая такие такой
при про над более менее очень через после перед между чем кто что-то
""".split())


def stem(token: str) -> str:
    return token[:6]


@dataclass
class Chunk:
    source: str          # путь относительно корня проекта
    header: str          # ближайший заголовок раздела
    text: str
    counts: Counter = field(default_factory=Counter)
    htokens: set = field(default_factory=set)


class Knowledge:
    """Индекс по markdown/текстовым файлам проекта."""

    MAX_FILE_SIZE = 400 * 1024
    MAX_DOC_SIZE = 8 * 1024 * 1024
    MAX_CHUNK = 1100
    TEXT_EXT = (".md", ".txt", ".csv", ".log", ".json")
    DOC_EXT = (".docx", ".xlsx")

    def __init__(self, root: str, extra_dirs: list[str] | None = None):
        self.root = root
        self.extra_dirs = extra_dirs or []
        self.chunks: list[Chunk] = []
        self.built_at = 0.0
        self.df: Counter = Counter()
        self._stamp = 0.0

    # ---------- построение ----------

    def _files(self):
        seen = set()
        roots = [(self.root, "")]
        for extra in self.extra_dirs:
            roots.append((extra, os.path.basename(extra.rstrip("/"))))
        for base, prefix in roots:
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = [d for d in dirnames if d not in
                               {".git", "__pycache__", "data", "node_modules", ".venv", "тест", "libs", "bin"}]
                for name in filenames:
                    low = name.lower()
                    is_text = low.endswith(self.TEXT_EXT)
                    is_doc = low.endswith(self.DOC_EXT)
                    if not (is_text or is_doc):
                        continue
                    path = os.path.join(dirpath, name)
                    if path in seen:
                        continue
                    limit = self.MAX_FILE_SIZE if is_text else self.MAX_DOC_SIZE
                    try:
                        if os.path.getsize(path) > limit:
                            continue
                    except OSError:
                        continue
                    seen.add(path)
                    rel = os.path.join(prefix, os.path.relpath(path, base)) if prefix else os.path.relpath(path, base)
                    yield path, rel

    def build(self) -> "Knowledge":
        chunks: list[Chunk] = []
        stamp = time.time()
        for path, rel in self._files():
            try:
                text = self._read(path)
            except (OSError, zipfile.BadZipFile, KeyError):
                continue
            chunks.extend(self._split(rel, text))
        self.chunks = chunks
        self.df = Counter()
        for chunk in chunks:
            for token in set(chunk.counts):
                self.df[token] += 1
        self.built_at = stamp
        self._stamp = time.time()
        return self

    @staticmethod
    def _read(path: str) -> str:
        low = path.lower()
        if low.endswith(".docx"):
            with zipfile.ZipFile(path) as archive:
                xml = archive.read("word/document.xml").decode("utf-8", "replace")
            xml = xml.replace("</w:p>", "\n").replace("<w:tab/>", "    ").replace("<w:br/>", "\n")
            return html.unescape(re.sub(r"<[^>]+>", "", xml))
        if low.endswith(".xlsx"):
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
                parts = []
                if "xl/sharedStrings.xml" in names:
                    shared = archive.read("xl/sharedStrings.xml").decode("utf-8", "replace")
                    parts.extend(html.unescape(t) for t in re.findall(r"<t[^>]*>(.*?)</t>", shared, re.S))
                for name in sorted(n for n in names if n.startswith("xl/worksheets/sheet")):
                    sheet = archive.read(name).decode("utf-8", "replace")
                    parts.extend(html.unescape(t) for t in re.findall(r"<t[^>]*>(.*?)</t>", sheet, re.S))
            return "\n".join(parts)
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()

    def _split(self, rel: str, text: str) -> list[Chunk]:
        header = ""
        chunks: list[Chunk] = []
        buffer: list[str] = []

        def flush():
            if not buffer:
                return
            body = "\n".join(buffer).strip()
            if len(body) > 20:
                counts = Counter(stem(t) for t in TOKEN_RE.findall(body.lower().replace("ё", "е"))
                                 if t not in STOPWORDS)
                htokens = {stem(t) for t in TOKEN_RE.findall(header.lower().replace("ё", "е"))
                           if t not in STOPWORDS}
                chunks.append(Chunk(rel, header, body, counts, htokens))
            buffer.clear()

        for line in text.splitlines():
            if line.startswith("#"):
                flush()
                header = line.lstrip("#").strip()
                buffer.append(line)
                continue
            if not line.strip():
                flush()
                continue
            buffer.append(line)
            if sum(len(x) for x in buffer) > self.MAX_CHUNK:
                flush()
        flush()
        return chunks

    def ensure(self, ttl: float = 600.0) -> "Knowledge":
        if not self.chunks or time.time() - self._stamp > ttl:
            self.build()
        return self

    # ---------- поиск ----------

    def search(self, query: str, limit: int = 3) -> list[tuple[float, Chunk]]:
        self.ensure()
        terms = [stem(t) for t in TOKEN_RE.findall(query.lower().replace("ё", "е"))
                 if t not in STOPWORDS]
        if not terms or not self.chunks:
            return []
        total = len(self.chunks)
        scored = []
        for chunk in self.chunks:
            score = 0.0
            for term in set(terms):
                tf = chunk.counts.get(term, 0)
                if not tf:
                    continue
                idf = math.log(1 + total / (1 + self.df.get(term, 0)))
                score += idf * (tf / (tf + 1.2))
                if term in chunk.htokens:
                    score *= 1.25
            if score > 0:
                scored.append((score, chunk))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:limit]


# ---------- необязательный ответ через LLM ----------

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"


def llm_chat(messages: list[dict], api_key: str, model: str = "deepseek-chat",
             base_url: str = "https://api.deepseek.com",
             timeout: int = 90, temperature: float = 0.2) -> str | None:
    if not api_key:
        return None
    payload = {"model": model, "temperature": temperature, "messages": messages}
    url = base_url.rstrip("/") + "/chat/completions"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"].strip()
    except (urllib.error.URLError, KeyError, IndexError, ValueError, TimeoutError) as exc:
        print(f"[llm] {exc}")
        return None


def llm_answer(question: str, fragments: list[tuple[float, Chunk]], api_key: str,
               model: str = "deepseek-chat", base_url: str = "https://api.deepseek.com",
               timeout: int = 60) -> str | None:
    if not api_key or not fragments:
        return None
    context = "\n\n".join(
        f"[{chunk.source} — {chunk.header}]\n{chunk.text[:1800]}" for _, chunk in fragments
    )
    messages = [
        {"role": "system", "content": (
            "Ты — Диляра Зайнуллина, помощник логиста ООО «Результат». Отвечай по-русски, кратко и по делу, "
            "только опираясь на приведённые фрагменты документов. Если ответа в них нет — "
            "так и скажи. В конце укажи источник: имя файла."
        )},
        {"role": "user", "content": f"Вопрос: {question}\n\nФрагменты:\n{context}"},
    ]
    return llm_chat(messages, api_key, model=model, base_url=base_url, timeout=timeout)


