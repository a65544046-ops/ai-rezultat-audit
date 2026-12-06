"""Пароли, сессии, CSRF, ограничение попыток входа."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from typing import Optional

from fastapi import Request

PBKDF2_ITERATIONS = 260_000
LOGIN_WINDOW = 300  # 5 минут
LOGIN_MAX_ATTEMPTS = 8
CHAT_WINDOW = 3600

_login_hits: dict[str, deque] = defaultdict(deque)
_chat_hits: dict[str, deque] = defaultdict(deque)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt, digest = stored.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        calc = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iterations)
        )
        return hmac.compare_digest(calc.hex(), digest)
    except (ValueError, TypeError):
        return False


def validate_password(password: str) -> Optional[str]:
    if len(password) < 10:
        return "Пароль должен быть не короче 10 символов"
    if not any(c.isalpha() for c in password):
        return "В пароле должна быть хотя бы одна буква"
    if not any(c.isdigit() for c in password):
        return "В пароле должна быть хотя бы одна цифра"
    if password.lower() in {"password12", "resultat12", "qwerty12345", "1234567890a"}:
        return "Пароль слишком простой"
    return None


# Фиктивный хеш: login считает PBKDF2 и для несуществующего email,
# чтобы не выдавать наличие аккаунта по времени ответа.
DUMMY_PASSWORD_HASH = hash_password("timing-only-not-a-real-password")


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def client_ip(request: Request) -> str:
    """Реальный IP. X-Forwarded-For принимаем только за доверенным прокси."""
    from . import config

    if config.TRUST_PROXY:
        cf = request.headers.get("cf-connecting-ip", "")
        if cf:
            return cf.strip()
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def login_allowed(ip: str, email: str) -> bool:
    key = f"{ip}|{email.lower().strip()}"
    q = _login_hits[key]
    now = time.time()
    while q and now - q[0] > LOGIN_WINDOW:
        q.popleft()
    return len(q) < LOGIN_MAX_ATTEMPTS


def record_login_failure(ip: str, email: str) -> None:
    key = f"{ip}|{email.lower().strip()}"
    if len(_login_hits) > 5000:
        now = time.time()
        for k in list(_login_hits):
            q = _login_hits[k]
            if not q or now - q[-1] > LOGIN_WINDOW:
                _login_hits.pop(k, None)
    _login_hits[key].append(time.time())


def reset_login_failures(ip: str, email: str) -> None:
    _login_hits.pop(f"{ip}|{email.lower().strip()}", None)


def chat_allowed(user_id: int) -> bool:
    from . import config

    q = _chat_hits[str(user_id)]
    now = time.time()
    while q and now - q[0] > CHAT_WINDOW:
        q.popleft()
    return len(q) < config.CHAT_RATE_PER_HOUR


def record_chat(user_id: int) -> None:
    _chat_hits[str(user_id)].append(time.time())


def set_csrf_cookie(response, token: str, secure: bool) -> None:
    response.set_cookie(
        "fin_csrf",
        token,
        max_age=60 * 60 * 24 * 7,
        httponly=False,
        samesite="lax",
        secure=secure,
        path="/",
    )


def csrf_ok(request: Request, token: str) -> bool:
    cookie = request.cookies.get("fin_csrf", "")
    header = request.headers.get("x-csrf-token", "")
    return bool(cookie and token and hmac.compare_digest(cookie, header))


def same_origin(request: Request) -> bool:
    origin = request.headers.get("origin") or ""
    referer = request.headers.get("referer") or ""
    host = request.headers.get("host", "")
    if not host:
        return False
    for value in (origin, referer):
        if not value:
            continue
        from urllib.parse import urlparse

        parsed = urlparse(value)
        if parsed.netloc == host:
            return True
    return False
