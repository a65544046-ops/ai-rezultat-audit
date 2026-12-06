"""Веб-поиск через DeepSeek Web Search (Chat Completions + deepseek_web_search)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request


def ask(query: str, api_key: str, base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-flash", timeout: int = 120) -> dict | None:
    """Возвращает {"answer": str, "sources": [{"title","url"}]} или None."""
    if not api_key or not query.strip():
        return None
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": (
                "Отвечай по-русски, кратко и по делу, только по найденным источникам. "
                "Если данных нет — так и скажи. В конце перечисли источники."
            )},
            {"role": "user", "content": query},
        ],
        "tools": [{"type": "deepseek_web_search", "name": "deepseek_web_search"}],
        "stream": False,
    }
    request = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        print(f"[web] {exc}")
        return None

    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError):
        return None
    content = (message.get("content") or "").strip()

    sources: list[dict] = []
    seen = set()
    for annotation in message.get("annotations") or []:
        citation = annotation.get("url_citation") or {}
        url = citation.get("url")
        if url and url not in seen:
            seen.add(url)
            sources.append({"title": citation.get("title") or url, "url": url})
    for step in message.get("server_tool_calls") or []:
        for call in step.get("calls") or []:
            for source in call.get("sources") or []:
                url = source.get("url")
                if url and url not in seen:
                    seen.add(url)
                    sources.append({"title": source.get("title") or url, "url": url})
    return {"answer": content, "sources": sources[:8]}
