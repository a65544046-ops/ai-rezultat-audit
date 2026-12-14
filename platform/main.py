"""Веб-приложение «Финансы ООО «Результат»»: FastAPI + SQLite + PWA + AI-чат."""

from __future__ import annotations

import asyncio
import fcntl
import http.client
import logging
import base64
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import time
import tempfile
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field

from . import management_reports, alfa_payments, autopay, chat, config, data, db, security, shifts, treasury

APP_DIR = config.APP_DIR
STATIC = config.STATIC_DIR


def refresh_one_alfa_status():
    """Reserve one due order across workers and ask the bank for its existing receipt."""
    if not alfa_payments.configured():
        return False
    now = int(time.time())
    with db.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""
            SELECT a.request_id FROM alfa_orders a
            LEFT JOIN alfa_status_schedule s ON s.request_id=a.request_id
            WHERE a.state NOT IN ('IMPLEMENTED','DELETED','REFUSEDBYBANK','REQUISITEERROR')
              AND COALESCE(s.next_check,0)<=?
            ORDER BY COALESCE(s.next_check,0), a.request_id LIMIT 1
        """, (now,)).fetchone()
        if row is None:
            return False
        request_id = row["request_id"]
        conn.execute("""INSERT INTO alfa_status_schedule(request_id,next_check) VALUES (?,?)
            ON CONFLICT(request_id) DO UPDATE SET next_check=excluded.next_check""",
            (request_id, now + 300))
    try:
        alfa_payments.process(request_id, False)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        logging.getLogger(__name__).warning("Alfa receipt lookup for request %s failed (%s)",
                                           request_id, type(exc).__name__)
    return True


async def poll_alfa_statuses():
    while True:
        try:
            processed = await asyncio.to_thread(refresh_one_alfa_status)
        except Exception:
            logging.getLogger(__name__).exception("Alfa receipt polling interrupted")
            processed = False
        await asyncio.sleep(1 if processed else 30)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    with db.db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS finance_refresh (
            slot INTEGER PRIMARY KEY CHECK (slot = 1), job TEXT NOT NULL, state TEXT NOT NULL,
            lease TEXT, deadline INTEGER NOT NULL DEFAULT 0, files TEXT NOT NULL DEFAULT '[]'
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS mail_tasks (
            id INTEGER PRIMARY KEY, owner INTEGER NOT NULL REFERENCES users(id), request_id TEXT NOT NULL,
            url TEXT NOT NULL, subject TEXT NOT NULL, sender TEXT NOT NULL, instruction TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'queued', result TEXT, lease TEXT, deadline INTEGER DEFAULT 0,
            UNIQUE(owner,request_id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS alfa_orders (request_id INTEGER PRIMARY KEY REFERENCES payment_requests(id),
            payload TEXT NOT NULL,state TEXT NOT NULL,checked_at TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS alfa_status_schedule (
            request_id INTEGER PRIMARY KEY REFERENCES alfa_orders(request_id) ON DELETE CASCADE,
            next_check INTEGER NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS treasury_attachments (
            request_id INTEGER NOT NULL REFERENCES payment_requests(id) ON DELETE CASCADE,
            digest TEXT NOT NULL, filename TEXT NOT NULL, extension TEXT NOT NULL,
            PRIMARY KEY(request_id,digest))""")
    db.cleanup_sessions()
    shifts.ensure_schema()
    autopay.seed()
    autopay.start_worker()
    poller = asyncio.create_task(poll_alfa_statuses())
    try:
        yield
    finally:
        poller.cancel()
        await asyncio.gather(poller, return_exceptions=True)


class BodyTooLarge(Exception):
    pass


class BodyLimitMiddleware:
    """Ограничивает тело API до 2 МБ, ingest — до 40 МБ, включая chunked."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return
        if path == "/api/ingest":
            limit = 40 * 1024 * 1024
        elif path.startswith("/api/treasury/"):
            limit = 15 * 1024 * 1024
        else:
            limit = 2 * 1024 * 1024
        headers = {k.lower(): v for k, v in (scope.get("headers") or [])}
        try:
            length = int(headers.get(b"content-length", b"0") or 0)
        except ValueError:
            length = 0
        if length > limit:
            await JSONResponse({"detail": "Слишком большой запрос"}, status_code=413)(scope, receive, send)
            return
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body", b"") or b"")
                if received > limit:
                    raise BodyTooLarge()
            return message

        try:
            await self.app(scope, limited_receive, send)
        except BodyTooLarge:
            await JSONResponse({"detail": "Слишком большой запрос"}, status_code=413)(scope, receive, send)


class AutopayVerifyIn(BaseModel):
    doc_ref: str = Field(min_length=3, max_length=500)
    doc_hash: str = Field(default="", max_length=64)


class AutopayBalanceIn(BaseModel):
    balance: float = Field(ge=0)


class AutopayArmIn(BaseModel):
    auto_pay: bool = True


class AutopayContractIn(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    content_b64: str = Field(min_length=20)


class ShiftIn(BaseModel):
    work_date: str
    customer: str = Field(default="", max_length=40)
    project: str = Field(min_length=1, max_length=80)
    object: str = Field(min_length=1, max_length=160)
    machine: str = Field(default="", max_length=120)
    hours: Optional[float] = Field(default=None, gt=0, le=24)
    day_hours: Optional[float] = Field(default=None, ge=0, le=24)
    night_hours: Optional[float] = Field(default=None, ge=0, le=24)
    description: str = Field(default="", max_length=1000)


class ShiftPatchIn(BaseModel):
    hours: Optional[float] = Field(default=None, gt=0, le=24)
    project: Optional[str] = Field(default=None, min_length=1, max_length=80)
    object: Optional[str] = Field(default=None, min_length=1, max_length=160)
    machine: Optional[str] = Field(default=None, max_length=120)
    description: Optional[str] = Field(default=None, max_length=1000)


class ShiftBulkIn(BaseModel):
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    customer: str = Field(default="", max_length=40)
    project: str = Field(min_length=1, max_length=40)
    object: str = Field(min_length=1, max_length=40)
    machine: str = Field(default="", max_length=40)
    rows: list[dict] = Field(default_factory=list, max_length=31)


class ShiftDecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")


class ShiftCloseIn(BaseModel):
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    customer: str = Field(min_length=2, max_length=200)
    contract: str = Field(default="", max_length=120)
    rate: float = Field(gt=0)
    vat_rate: float = Field(default=22, ge=0, le=100)
    base_salary: float = Field(default=50000, ge=0)


app = FastAPI(title=config.APP_NAME, version=config.APP_VERSION, lifespan=lifespan)
app.add_middleware(BodyLimitMiddleware)
if config.TRUSTED_HOSTS:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.TRUSTED_HOSTS)
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


# ---------- схемы ----------
TRUSTED_HOURS = 7 * 24


class LoginIn(BaseModel):
    trusted_device: bool = False
    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=1, max_length=200)


class ChangePasswordIn(BaseModel):
    current: str
    new: str


class UserCreateIn(BaseModel):
    email: str
    name: str
    role: str = "viewer"
    password: str
    hourly_rate: float = Field(default=0, ge=0, le=1000000)


class UserPatchIn(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    is_active: Optional[bool] = None
    hourly_rate: Optional[float] = Field(default=None, ge=0, le=1000000)


class InviteIn(BaseModel):
    email: str = Field(min_length=3, max_length=160)
    name: str = Field(default="", max_length=120)
    role: str = "viewer"


class InviteTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class InviteAcceptIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    name: str = Field(default="", max_length=120)
    password: str = Field(min_length=1, max_length=200)


class IngestIn(BaseModel):
    files: dict[str, object]


class CashActualIn(BaseModel):
    as_of: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    alfa: float = Field(ge=0)
    vtb: float = Field(default=0, ge=0)
    source: str = Field(default="", max_length=200)


class ThreadIn(BaseModel):
    title: str = "Новый диалог"


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


class TreasuryIn(BaseModel):
    request_date: str = ""
    due_date: str = ""
    counterparty: str = Field(min_length=1, max_length=200)
    inn: str = Field(default="", max_length=20)
    bank_bic: str = Field(default="", max_length=9)
    bank_account: str = Field(default="", max_length=20)
    bank_name: str = Field(default="", max_length=200)
    amount: float = Field(gt=0, le=1_000_000_000)
    purpose: str = Field(default="", max_length=2000)
    project: str = Field(default="", max_length=200)
    expense_article: str = Field(default="", max_length=200)
    invoice_number: str = Field(default="", max_length=80)
    invoice_url: str = Field(default="", max_length=1000)
    initiator: str = Field(default="", max_length=120)
    priority: str = "normal"
    note: str = Field(default="", max_length=2000)


class TreasuryPatchIn(BaseModel):
    request_date: Optional[str] = None
    due_date: Optional[str] = None
    counterparty: Optional[str] = Field(default=None, min_length=1, max_length=200)
    inn: Optional[str] = None
    amount: Optional[float] = Field(default=None, gt=0, le=1_000_000_000)
    purpose: Optional[str] = None
    project: Optional[str] = None
    expense_article: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_url: Optional[str] = None
    initiator: Optional[str] = None
    priority: Optional[str] = None
    note: Optional[str] = None


class TreasuryPayIn(BaseModel):
    paid_at: str = ""
    note: str = ""


class PayResultIn(BaseModel):
    ok: bool
    error: str = Field(default="", max_length=2000)


class TreasurySelectIn(BaseModel):
    ids: list[int] = Field(default_factory=list, max_length=500)
    selected: bool = True


class TreasuryIngestItem(BaseModel):
    """Заявка из внешней системы (бот): идемпотентна по note."""
    external_id: str = Field(default="", max_length=120)
    counterparty: str = Field(min_length=1, max_length=200)
    inn: str = Field(default="", max_length=20)
    bank_bic: str = Field(default="", max_length=9)
    bank_account: str = Field(default="", max_length=20)
    bank_name: str = Field(default="", max_length=200)
    amount: float = Field(gt=0, le=1_000_000_000)
    purpose: str = Field(default="", max_length=2000)
    project: str = Field(default="", max_length=200)
    expense_article: str = Field(default="", max_length=200)
    invoice_number: str = Field(default="", max_length=80)
    invoice_url: str = Field(default="", max_length=1000)
    request_date: str = Field(default="", max_length=20)
    due_date: str = Field(default="", max_length=20)
    initiator: str = Field(default="", max_length=120)
    priority: str = Field(default="normal", max_length=20)
    status: str = Field(default="pending", pattern="^(pending|paid|cancelled)$")
    paid_at: str = Field(default="", max_length=20)
    paid_amount: Optional[float] = None
    bank_number: str = Field(default="", max_length=60)
    note: str = Field(default="", max_length=2000)


class TreasuryIngestIn(BaseModel):
    items: list[TreasuryIngestItem] = Field(default_factory=list, max_length=500)
    source: str = Field(default="bot", max_length=40)


class RegisterIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


class RegisterDecideIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    comment: str = Field(default="", max_length=2000)


# ---------- auth helpers ----------
def read_access(request: Request) -> dict:
    """Доступ на чтение: сессия пользователя ИЛИ заголовок X-Read-Token / X-Write-Token."""
    supplied = request.headers.get("x-read-token", "")
    if config.READ_TOKEN and supplied and hmac.compare_digest(supplied, config.READ_TOKEN):
        return {"id": 0, "name": "read-token", "email": "read-only@token", "role": "viewer"}
    write = request.headers.get("x-write-token", "")
    if config.WRITE_TOKEN and write and hmac.compare_digest(write, config.WRITE_TOKEN):
        service = db.get_user_by_email("<EMAIL>")
        if service:
            return service
    return current_user(request)


def current_user(request: Request) -> dict:
    token = request.cookies.get(config.SESSION_COOKIE)
    if not token:
        raise HTTPException(status_code=401, detail="Требуется вход")
    user = db.get_session(security.token_hash(token))
    if not user:
        raise HTTPException(status_code=401, detail="Сессия истекла")
    path = request.url.path
    if user.get("must_change") and path not in {
        "/api/me", "/api/change-password", "/api/logout", "/api/shifts/options",
    }:
        raise HTTPException(status_code=403, detail="Сначала смените пароль")
    if path == "/api/me/sessions" or (request.method == "DELETE" and path.startswith("/api/me/sessions/")):
        return user
    if user.get("role") == "driver":
        allowed = path in {"/api/me", "/api/change-password", "/api/logout", "/api/screenshot"} or path.startswith("/api/shifts")
        if not allowed:
            raise HTTPException(status_code=403, detail="Доступ только к сменам")
    if user.get("role") == "logist":
        allowed = (
            path in {"/api/me", "/api/change-password", "/api/logout", "/api/snapshot", "/api/screenshot", "/api/data-health", "/api/ai-loop", "/api/self-improve"}
            or path.startswith("/api/shifts")
            or path.startswith("/api/chat")
        )
        if not allowed:
            raise HTTPException(status_code=403, detail="Логисту доступны смены, документы и чат")
    return user


def require_owner(user: dict = Depends(current_user)) -> dict:
    if user.get("role") != "owner":
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    return user


def require_close(user: dict = Depends(current_user)) -> dict:
    if user.get("role") not in {"owner", "accountant", "logist"}:
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    return user


def write_access(request: Request) -> dict:
    """Доступ на редактирование: сессия пользователя ИЛИ заголовок X-Write-Token."""
    supplied = request.headers.get("x-write-token", "")
    if config.WRITE_TOKEN and supplied and hmac.compare_digest(supplied, config.WRITE_TOKEN):
        service = db.get_user_by_email("<EMAIL>")
        if service:
            return service
        return {"id": 1, "name": "write-token", "email": "write@token", "role": "accountant"}
    return current_user(request)


def require_editor(user: dict = Depends(write_access)) -> dict:
    if user.get("role") not in {"owner", "accountant"}:
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    return user


def _treasury_date(value: str, default: str = "") -> str:
    value = (value or "").strip()
    if not value:
        return default
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        raise HTTPException(status_code=400, detail="Дата должна быть в формате ГГГГ-ММ-ДД")


def csrf_guard(request: Request) -> None:
    token = request.headers.get("x-csrf-token", "")
    if security.csrf_ok(request, token):
        return
    supplied = request.headers.get("x-write-token", "")
    if config.WRITE_TOKEN and supplied and hmac.compare_digest(supplied, config.WRITE_TOKEN):
        return
    raise HTTPException(status_code=403, detail="CSRF token missing or invalid")


def ingest_guard(request: Request) -> None:
    """Отдельная авторизация машинных вызовов: заголовок X-Ingest-Token, без сессии."""
    if not config.INGEST_TOKEN or config.INGEST_TOKEN.startswith("CHANGE_ME"):
        raise HTTPException(status_code=503, detail="Машинный доступ не настроен: задайте INGEST_TOKEN")
    supplied = request.headers.get("x-ingest-token", "")
    if not hmac.compare_digest(supplied, config.INGEST_TOKEN):
        raise HTTPException(status_code=401, detail="Неверный ingest-токен")


def set_session(response, token: str, hours: int) -> None:
    response.set_cookie(
        config.SESSION_COOKIE,
        token,
        max_age=hours * 3600,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE or hours == TRUSTED_HOURS,
        path="/",
    )


def public_user(user: dict) -> dict:
    return {
        "id": user["id"],
        "email": user["email"],
        "name": user["name"],
        "role": user["role"],
        "must_change": bool(user.get("must_change")),
        "hourly_rate": float(user.get("hourly_rate") or 0),
    }


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; font-src 'self'; manifest-src 'self'; worker-src 'self'; "
        "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    )
    if config.ENABLE_HSTS and (request.url.scheme == "https" or config.TRUST_PROXY):
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# ---------- страницы ----------
def has_session(request: Request) -> bool:
    token = request.cookies.get(config.SESSION_COOKIE)
    return bool(token and db.get_session(security.token_hash(token)))


@app.get("/")
def index(request: Request):
    if not has_session(request):
        return RedirectResponse("/login", status_code=302)
    return FileResponse(STATIC / "index.html")


@app.get("/login")
def login_page(request: Request):
    if has_session(request):
        return RedirectResponse("/", status_code=302)
    response = FileResponse(STATIC / "login.html")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/invite")
def invite_page():
    response = FileResponse(STATIC / "invite.html")
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    return FileResponse(
        STATIC / "sw.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@app.get("/favicon.ico")
def favicon():
    icon = STATIC / "icons" / "icon-192.png"
    if icon.exists():
        return FileResponse(icon, media_type="image/png")
    return JSONResponse({}, status_code=204)


# ---------- auth ----------
@app.post("/api/login")
def login(body: LoginIn, request: Request):
    if request.headers.get("origin") and not security.same_origin(request):
        raise HTTPException(status_code=403, detail="Неверный origin")
    ip = security.client_ip(request)
    email = body.email.strip().lower()
    if not security.login_allowed(ip, email):
        db.audit(None, "login_blocked", {"email": email}, ip)
        raise HTTPException(status_code=429, detail="Слишком много попыток. Повторите через 5 минут")
    user = db.get_user_by_email(email)
    candidate_hash = user["password_hash"] if user else security.DUMMY_PASSWORD_HASH
    password_ok = security.verify_password(body.password, candidate_hash)
    if not user or not user.get("is_active") or not password_ok:
        security.record_login_failure(ip, email)
        db.audit(user["id"] if user else None, "login_failed", {"email": email}, ip)
        raise HTTPException(status_code=401, detail="Неверный email или пароль")
    security.reset_login_failures(ip, email)
    token = security.new_token()
    trusted = body.trusted_device and not user.get("must_change")
    hours = TRUSTED_HOURS if trusted else config.SESSION_HOURS
    db.create_session(user["id"], security.token_hash(token), hours, ip, request.headers.get("user-agent", ""))
    csrf = security.new_token()
    db.audit(user["id"], "login", {"email": email}, ip)
    response = JSONResponse({"user": public_user(user)})
    set_session(response, token, hours)
    security.set_csrf_cookie(response, csrf, config.COOKIE_SECURE)
    return response


def device_id(digest: str) -> str:
    return hashlib.sha256(("device:" + digest).encode()).hexdigest()


def active_devices(user_id: int):
    with db.db() as conn:
        return conn.execute(
            "SELECT token_hash, user_agent, created_at, expires_at FROM sessions "
            "WHERE user_id = ? AND expires_at > ? ORDER BY created_at DESC",
            (user_id, time.time()),
        ).fetchall()


@app.get("/api/me/sessions")
def list_devices(request: Request, user: dict = Depends(current_user)):
    current = security.token_hash(request.cookies[config.SESSION_COOKIE])
    return JSONResponse({"devices": [
        {"id": device_id(row["token_hash"]), "current": row["token_hash"] == current,
         "agent": row["user_agent"], "created": row["created_at"], "expires": row["expires_at"]}
        for row in active_devices(user["id"])
    ]}, headers={"Cache-Control": "no-store"})


@app.delete("/api/me/sessions/{identifier}")
def revoke_device(identifier: str, request: Request, user: dict = Depends(current_user)):
    csrf_guard(request)
    current = security.token_hash(request.cookies[config.SESSION_COOKIE])
    for row in active_devices(user["id"]):
        digest = row["token_hash"]
        if device_id(digest) == identifier and digest != current:
            db.delete_session(digest)
            db.audit(user["id"], "device_logout", None, security.client_ip(request))
            return {"ok": True}
    raise HTTPException(status_code=404, detail="Другой активный сеанс не найден")


@app.post("/api/logout")
def logout(request: Request, user: dict = Depends(current_user)):
    csrf_guard(request)
    token = request.cookies.get(config.SESSION_COOKIE)
    if token:
        db.delete_session(security.token_hash(token))
    db.audit(user["id"], "logout", None, security.client_ip(request))
    response = JSONResponse({"ok": True})
    response.delete_cookie(config.SESSION_COOKIE, path="/")
    response.delete_cookie(config.CSRF_COOKIE, path="/")
    return response


@app.get("/api/me")
def me(request: Request, user: dict = Depends(current_user)):
    csrf = request.cookies.get(config.CSRF_COOKIE) or security.new_token()
    payload = {
        "user": public_user(user),
        "csrf": csrf,
        "ai_enabled": bool(config.AI_API_KEY),
        "ai_model": config.AI_MODEL if config.AI_API_KEY else None,
        "sync_enabled": bool(config.COLLECTORS_ENABLED),
        "remote_sync_enabled": remote_refresh_enabled(),
        "version": config.APP_VERSION,
    }
    response = JSONResponse(payload)
    security.set_csrf_cookie(response, csrf, config.COOKIE_SECURE)
    return response


@app.post("/api/change-password")
def change_password(body: ChangePasswordIn, request: Request, user: dict = Depends(current_user)):
    csrf_guard(request)
    fresh = db.get_user(user["id"])
    if not fresh or not security.verify_password(body.current, fresh["password_hash"]):
        raise HTTPException(status_code=400, detail="Текущий пароль неверен")
    try:
        db.set_password(user["id"], body.new)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.audit(user["id"], "password_change", None, security.client_ip(request))
    if user["email"] == config.ADMIN_EMAIL:
        try:
            (config.APP_DIR / ".admin-password").unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
    response = JSONResponse({"ok": True, "relogin": True})
    response.delete_cookie(config.SESSION_COOKIE, path="/")
    return response


# ---------- данные ----------
@app.get("/api/management/reports/{kind}")
def financial_report(kind: str, start: str = "", end: str = "", machine: str = "all", user: dict = Depends(read_access)):
    if user.get("role") not in {"owner","accountant"}:
        raise HTTPException(status_code=403)
    book = data.read_json(config.DATA_DIR / "management-reports.json", {}) or {}
    if not book:
        raise HTTPException(status_code=503, detail="Ожидается загрузка регистров")
    if kind not in {"opu","odds"}:
        raise HTTPException(status_code=404)
    default = max(book["months"]) if kind == "opu" else datetime.now(timezone.utc).astimezone(management_reports.MSK).date().isoformat()[:7]
    first = start or default+"-01"
    try:
        requested = date.fromisoformat(first)
        last = end or (requested.replace(day=management_reports.calendar.monthrange(requested.year,requested.month)[1]).isoformat()
                       if kind=="opu" else datetime.now(management_reports.MSK).date().isoformat())
        if kind=="opu":
            result=management_reports.opu(book,first,last,machine)
            result.update(budget=management_reports.budget(book), machines=book["machines"])
            journal=book.get("journal") or {}
            if machine=="all" and first<=(journal.get("through") or "") and last>="2026-01-01":
                values=[v for day,v in journal["days"].items() if first<=day<=last]
                result["company"]={k:sum(v[k] for v in values)/100 for k in ("sales","vat","production","office","other")}
                result["company"]["through"]=min(last,journal["through"])
        else:
            result=management_reports.cash(book,first,last)
            result["current_bank"]=data.direct_balances(data.read_json(config.DATA_DIR/"direct_bank.json",{}) or {},datetime.now(timezone.utc))
    except ValueError as exc:
        raise HTTPException(status_code=422,detail=str(exc))
    return JSONResponse(dict(period_from=first,period_to=last,**result),headers={"Cache-Control":"private, no-store"})


@app.get("/api/management/fleet")
def management_fleet(user: dict = Depends(current_user)):
    if user.get("role") not in {"owner", "accountant"}:
        raise HTTPException(status_code=403, detail="Раздел доступен владельцу и бухгалтеру")
    periods = data.read_json(config.DATA_DIR / "fleet.json", {}) or {}
    with db.db() as conn:
        rows = conn.execute("""SELECT substr(work_date,1,7) AS month, project, object, status,
            sum(hours) AS hours, sum(amount) AS pay FROM shifts WHERE status IN ('submitted','approved')
            GROUP BY month,project,object,status ORDER BY month DESC,project,object""").fetchall()
    return JSONResponse(dict(periods=periods, shifts=[dict(row) for row in rows],
                             machines=[dict(code=p["code"],name=p["machine"]) for p in shifts.PROJECTS if p["kind"]=="machine"]),
                        headers={"Cache-Control": "private, no-store"})


@app.get("/api/management")
def management_snapshot(user: dict = Depends(read_access)):
    """Сводный управленческий снимок: P&L, ДДС, баланс-каркас, бюджет, scorecard."""
    path = config.APP_DIR / "data" / "management.json" if hasattr(config, "APP_DIR") else __import__("pathlib").Path(__file__).resolve().parent / "data" / "management.json"
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        bank = data.direct_balances(data.read_json(config.DATA_DIR / "direct_bank.json", {}) or {}, datetime.now(timezone.utc))
        report["current_bank"] = bank
        report["dds"]["cash"] = bank["amount"]
        return JSONResponse(report, headers={"Cache-Control":"private, no-store"})
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Управленческий снимок не найден")


@app.get("/api/snapshot")
def snapshot(user: dict = Depends(read_access)):
    return data.build_snapshot()


@app.get("/api/mailbox")
def mailbox(user: dict = Depends(require_owner)):
    result = data.read_json(config.DATA_DIR / "mailbox.json", None)
    if not result:
        raise HTTPException(status_code=404, detail="Первый снимок почты ещё не получен")
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


class MailTaskIn(BaseModel):
    url: str = Field(max_length=1200)
    instruction: str = Field(min_length=1, max_length=2500)
    request_id: uuid.UUID


class MailResultIn(BaseModel):
    id: int
    lease: uuid.UUID
    result: str = Field(min_length=1, max_length=16000)


@app.post("/api/mailbox/tasks")
def create_mail_task(body: MailTaskIn, request: Request, user: dict = Depends(require_owner)):
    csrf_guard(request)
    instruction = body.instruction.strip()
    if not instruction:
        raise HTTPException(status_code=422, detail="Введите задание")
    key = str(body.request_id)
    with db.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT id,url,instruction FROM mail_tasks WHERE owner=? AND request_id=?",
                                (user["id"], key)).fetchone()
        if existing:
            if existing["url"] != body.url or existing["instruction"] != instruction:
                raise HTTPException(status_code=409, detail="Идентификатор задания уже использован")
            return {"id": existing["id"]}
        box = data.read_json(config.DATA_DIR / "mailbox.json", {}) or {}
        item = next((r for r in box.get("items", []) if r["url"] == body.url), None)
        if not item or not body.url.startswith("https://e.mail.ru/inbox/"):
            raise HTTPException(status_code=404, detail="Письмо отсутствует во входящих")
        cur = conn.execute("""INSERT INTO mail_tasks(owner,request_id,url,subject,sender,instruction)
            VALUES (?,?,?,?,?,?)""", (user["id"], key, item["url"], item["subject"], item["sender"], instruction))
        return {"id": cur.lastrowid}


@app.get("/api/mailbox/tasks")
def mail_tasks(user: dict = Depends(require_owner)):
    with db.db() as conn:
        rows = conn.execute("""SELECT id,url,subject,instruction,result,state FROM mail_tasks
            WHERE owner=? ORDER BY id DESC LIMIT 150""", (user["id"],)).fetchall()
    return JSONResponse([dict(r) for r in rows], headers={"Cache-Control":"private, no-store"})


@app.post("/api/mail-work/claim")
def claim_mail_task(request: Request):
    ingest_guard(request)
    now = int(time.time())
    with db.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT id,url,subject,sender,instruction FROM mail_tasks
            WHERE state='queued' OR (state='working' AND deadline<?) ORDER BY id LIMIT 1""", (now,)).fetchone()
        if not row:
            return {"task": None}
        lease = str(uuid.uuid4())
        conn.execute("UPDATE mail_tasks SET state='working',lease=?,deadline=? WHERE id=?", (lease, now+1800, row["id"]))
        return {"task": dict(row, lease=lease)}


@app.post("/api/mail-work/result")
def finish_mail_task(body: MailResultIn, request: Request):
    ingest_guard(request)
    with db.db() as conn:
        task = conn.execute("SELECT state,lease,result FROM mail_tasks WHERE id=?", (body.id,)).fetchone()
        if not task or task["lease"] != str(body.lease):
            raise HTTPException(status_code=409, detail="Задание передано другому обработчику")
        if task["state"] == "done" and task["result"] != body.result:
            raise HTTPException(status_code=409, detail="Результат уже сохранён")
        conn.execute("UPDATE mail_tasks SET state='done',result=? WHERE id=? AND lease=?",
                     (body.result, body.id, str(body.lease)))
    return {"ok": True}


@app.get("/api/kontur/{register}")
def kontur_register(register: str, user: dict = Depends(current_user)):
    if user.get("role") not in {"owner", "accountant"}:
        raise HTTPException(status_code=403, detail="Доступно владельцу и бухгалтеру")
    files = {"sections": "evrika-sections.json"}
    if register not in files:
        raise HTTPException(status_code=404, detail="Неизвестный регистр")
    snapshot = data.read_json(config.DATA_DIR / files[register], None)
    if not snapshot:
        raise HTTPException(status_code=404, detail="Первый снимок ещё не получен")
    return JSONResponse(snapshot, headers={"Cache-Control": "private, no-store"})


@app.get("/api/accounts")
def accounts(user: dict = Depends(read_access)):
    return {"accounts": data.build_snapshot().get("osv", {}).get("accounts", [])}


# ---------- данные как актив (модуль 2) ----------
@app.get("/api/data-health")
def data_health(user: dict = Depends(current_user)):
    """DPO-метрики: полнота, свежесть и качество данных в платформе."""
    if user.get("role") not in {"owner", "accountant", "logist"}:
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    stats = db.data_health()
    return stats


@app.get("/api/ai-loop")
def ai_loop(user: dict = Depends(current_user)):
    """Петля качества: правки людей как траектории для улучшения правил и промтов."""
    if user.get("role") not in {"owner", "accountant", "logist"}:
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    return db.ai_loop_stats()


@app.get("/api/self-improve")
def self_improve(user: dict = Depends(current_user)):
    """Срез по всем разделам и план улучшений (петля развития платформы)."""
    if user.get("role") not in {"owner", "accountant", "logist"}:
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    return db.self_improve_report()


@app.get("/healthz")
def healthz():
    try:
        with db.db() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception:
        return JSONResponse({"ok": False, "version": config.APP_VERSION, "ai_enabled": bool(config.AI_API_KEY)}, status_code=503)
    return {"ok": True, "version": config.APP_VERSION, "ai_enabled": bool(config.AI_API_KEY)}


INGEST_FILES = {
    "management-reports.json", "fleet.json", "mailbox.json", "evrika-sections.json", "osv.json", "osv-raw.json", "context.json", "documents.json", "ens_balance.json", "direct_bank.json",
    "creditors.json", "debtors.json", "loans.json", "bank_operations.json",
}


@app.post("/api/ingest")
def ingest(body: IngestIn, request: Request):
    """Приём снимков с Mac-сборщика. Только по отдельному токену, без сессии."""
    ingest_guard(request)
    if not body.files:
        raise HTTPException(status_code=400, detail="Нет файлов")
    unknown = set(body.files) - INGEST_FILES
    if unknown:
        raise HTTPException(status_code=400, detail="Недопустимые файлы: " + ", ".join(sorted(unknown)))
    def valid_snapshot(name: str, value: object) -> bool:
        if not isinstance(value, dict):
            return False
        if name == "management-reports.json":
            return isinstance(value,dict) and all(k in value for k in ("months","machines","fuel","days","cash","payroll"))
        if name == "fleet.json":
            return isinstance(value, dict) and bool(value) and all(isinstance(p, dict)
                and isinstance(p.get("machines"), dict) and isinstance(p.get("as_of"), str)
                and all(isinstance(r, dict) and isinstance(r.get("name"), str)
                        for r in p["machines"].values()) for p in value.values())
        if name == "mailbox.json":
            def valid_link(r):
                return isinstance(r, dict) and isinstance(r.get("url"), str) and r["url"].startswith("https://e.mail.ru/")
            return (value.get("account") == "<MAIL_ACCOUNT>" and data.parse_ts(value.get("synced_at")) is not None
                    and isinstance(value.get("folders"), list) and all(valid_link(r) and isinstance(r.get("name"), str) for r in value["folders"])
                    and isinstance(value.get("items"), list) and len(value["items"]) <= 40 and all(
                        valid_link(r) and all(isinstance(r.get(k), str) for k in ("sender", "subject", "date"))
                        and isinstance(r.get("unread"), bool) for r in value["items"]))
        if name == "evrika-sections.json":
            if value.get("inn") != config.COMPANY_INN or not data.parse_ts(value.get("synced_at")):
                return False
            sections = value.get("sections")
            return isinstance(sections, list) and bool(sections) and all(
                isinstance(s, dict) and isinstance(s.get("rows"), list) and isinstance(s.get("notes"), list)
                and all(isinstance(s.get(k), str) for k in ("name", "group", "url"))
                and all(isinstance(r, dict) and isinstance(r.get("cells"), list)
                        and all(isinstance(c, str) for c in r["cells"]) for r in s["rows"])
                for s in sections)
        if name == "direct_bank.json":
            banks = value.get("banks")
            return (value.get("inn") == config.COMPANY_INN and data.parse_ts(value.get("synced_at")) is not None
                    and isinstance(banks, dict) and set(banks) == {"alfa", "vtb"}
                    and all(isinstance(r, dict) and data.parse_ts(r.get("checked_at")) is not None
                            and (r.get("amount") is None or (type(r["amount"]) in (int, float)
                                 and abs(r["amount"]) < float("inf") and data.parse_ts(r.get("as_of")) is not None))
                            for r in banks.values()))
        if name == "ens_balance.json":
            as_of = data.parse_ts(value.get("as_of"))
            return (value.get("inn") == config.COMPANY_INN and as_of is not None
                    and as_of <= datetime.now(timezone.utc) and data.parse_ts(value.get("synced_at")) is not None
                    and all(type(value.get(k)) in (float, int) and abs(value[k]) < float("inf")
                            for k in ("balance", "upcoming", "to_pay", "reserved")))
        if name == "osv.json":
            accounts = value.get("accounts")
            metrics = value.get("metrics")
            return isinstance(accounts, dict) and all(isinstance(v, dict) for v in accounts.values()) and isinstance(metrics, dict)
        if name == "bank_operations.json":
            return isinstance(value.get("items"), list)
        if name == "documents.json":
            return isinstance(value.get("groups"), list)
        if name == "debtors.json":
            rows = value.get("items")
            return isinstance(rows, list) and all(
                isinstance(row, dict) and isinstance(row.get("name"), str) and row["name"].strip()
                and type(row.get("debit")) in (int, float) and 0 <= row["debit"] < float("inf")
                for row in rows
            )
        if name == "loans.json":
            return isinstance(value.get("lenders"), list)
        return True

    total = 0
    prepared = {}
    for name, value in body.files.items():
        if not isinstance(value, (dict, list)):
            raise HTTPException(status_code=400, detail=f"{name}: нужен объект или массив")
        if not valid_snapshot(name, value):
            raise HTTPException(status_code=422, detail=f"{name}: неверная структура снимка")
        raw = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
        size = len(raw.encode("utf-8"))
        total += size
        if size > 20 * 1024 * 1024 or total > 40 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Слишком большой пакет")
        prepared[name] = raw
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with (config.DATA_DIR / ".ingest.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if "documents.json" in prepared:
            old_catalog = data.read_json(config.DATA_DIR/"documents.json", {}) or {}
            old_date = data.parse_ts(old_catalog.get("synced_at"))
            new_date = data.parse_ts(body.files["documents.json"].get("synced_at"))
            if old_date and (not new_date or new_date < old_date):
                del prepared["documents.json"]
        if "ens_balance.json" in prepared:
            old = data.read_json(config.DATA_DIR / "ens_balance.json", {}) or {}
            if str(old.get("as_of", "")) > body.files["ens_balance.json"]["as_of"]:
                raise HTTPException(status_code=409, detail="На сервере более свежее сальдо ЕНС")
        for name in prepared.keys() & {"mailbox.json", "evrika-sections.json", "direct_bank.json", "osv.json", "bank_operations.json", "creditors.json", "debtors.json"}:
            old = data.read_json(config.DATA_DIR / name, {}) or {}
            previous = data.parse_ts(old.get("synced_at"))
            incoming = data.parse_ts(body.files[name].get("synced_at"))
            if previous and (not incoming or incoming < previous):
                raise HTTPException(status_code=409, detail="На сервере более свежая выгрузка: " + name)
        if "evrika-sections.json" in prepared:
            name = "evrika-sections.json"
            snapshot = body.files[name]
            prior = (data.read_json(config.DATA_DIR / name, {}) or {}).get("service_readings", {}).get("ndsplus", {})
            incoming = snapshot.setdefault("service_readings", {}).setdefault("ndsplus", {})
            if prior.get("periods") and (not incoming.get("ok") or "periods" not in incoming):
                incoming["ok"] = False
                by_period = {p["period"]: p for p in prior["periods"]}
                by_period.update({p["period"]: p for p in incoming.get("periods", [])})
                incoming["periods"] = list(by_period.values())
                prepared[name] = json.dumps(snapshot, ensure_ascii=False)
        written = []
        for name, raw in prepared.items():
            path = config.DATA_DIR / name
            if path.exists():
                shutil.copy2(path, path.with_name(path.name + ".bak"))
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(raw, encoding="utf-8")
            try:
                tmp.chmod(0o600)
            except OSError:
                pass
            os.replace(tmp, path)
            written.append(name)
    matched = []
    if "bank_operations.json" in written:
        matched = treasury.sync_matches()
        if matched:
            db.audit(None, "treasury_auto_match", {"count": len(matched), "items": matched, "via": "ingest"}, security.client_ip(request))
    db.audit(None, "ingest", {"files": written, "bytes": total, "matched": len(matched)}, security.client_ip(request))
    return {"ok": True, "files": written, "bytes": total, "matched": matched}


@app.get("/api/health")
def health(user: dict = Depends(current_user)):
    return data.health()


@app.get("/api/audit")
def audit_log(limit: int = 100, user: dict = Depends(require_owner)):
    return {"items": db.list_audit(limit)}


class ScreenshotIn(BaseModel):
    kind: str = Field(default="print", max_length=24)
    page: str = Field(default="", max_length=64)


@app.post("/api/screenshot")
def screenshot_log(payload: ScreenshotIn, request: Request, user: dict = Depends(current_user)):
    """Фиксация попытки скриншота/ухода со страницы личного кабинета."""
    csrf_guard(request)
    ip = request.client.host if request.client else ""
    agent = (request.headers.get("user-agent") or "")[:200]
    db.audit(user["id"], "screenshot_" + (payload.kind or "print")[:20],
             {"page": payload.page, "ua": agent}, ip)
    return {"ok": True}


@app.get("/api/screenshots")
def screenshots(limit: int = 100, user: dict = Depends(require_owner)):
    items = [a for a in db.list_audit(500) if str(a.get("action") or "").startswith("screenshot")]
    return {"items": items[: max(1, min(limit, 500))]}


def remote_refresh_enabled() -> bool:
    return bool(not config.COLLECTORS_ENABLED and config.INGEST_TOKEN
                and not config.INGEST_TOKEN.startswith("CHANGE_ME"))


def enqueue_refresh() -> dict:
    with db.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT job, state FROM finance_refresh WHERE slot=1").fetchone()
        if row and row["state"] in ("queued", "running"):
            return {"job": row["job"], "state": row["state"]}
        job = uuid.uuid4().hex
        conn.execute("INSERT OR REPLACE INTO finance_refresh(slot, job, state) VALUES(1, ?, 'queued')", (job,))
        return {"job": job, "state": "queued"}


@app.get("/api/sync/status/{job}")
def refresh_status(job: str, user: dict = Depends(require_owner)):
    with db.db() as conn:
        row = conn.execute("SELECT state, files FROM finance_refresh WHERE job=?", (job,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Запрос обновления уже заменён новым")
    return {"state": row["state"], "files": json.loads(row["files"])}


@app.post("/api/kontur/due/{mode}")
def kontur_due(mode: str, request: Request):
    ingest_guard(request)
    if mode not in {"office", "standby"}:
        raise HTTPException(status_code=404)
    now = datetime.now(timezone.utc)
    due = []
    for source, name, hours in (("sections", "evrika-sections.json", 3),):
        stamp = data.parse_ts((data.read_json(config.DATA_DIR / name, {}) or {}).get("synced_at"))
        threshold = hours + (1 if mode == "standby" else 0)
        if not stamp or (now - stamp).total_seconds() >= threshold * 3600:
            due.append(source)
    return {"due": due}


@app.post("/api/sync/standby")
def standby_status(request: Request):
    """Allow the standby collector to fill only gaps left by scheduled office runs."""
    ingest_guard(request)
    now = datetime.now(timezone.utc)
    due = []
    for name in ("osv.json", "bank_operations.json", "creditors.json", "debtors.json"):
        item = data.read_json(config.DATA_DIR / name, {}) or {}
        stamp = data.parse_ts(item.get("synced_at"))
        if not stamp or not data.is_today(stamp, now) or (now - stamp).total_seconds() >= 1200:
            due.append(name)
    return {"due": due}


@app.post("/api/sync/claim")
def claim_refresh(request: Request):
    ingest_guard(request)
    with db.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        now = int(time.time())
        row = conn.execute("""SELECT job FROM finance_refresh WHERE slot=1
                            AND (state='queued' OR (state='running' AND deadline<=?))""", (now,)).fetchone()
        if not row:
            return {"job": None}
        lease = uuid.uuid4().hex
        conn.execute("UPDATE finance_refresh SET state='running', lease=?, deadline=? WHERE slot=1",
                     (lease, now + 600))
        return {"job": row["job"], "lease": lease}


class RefreshReceipt(BaseModel):
    job: str = Field(max_length=32)
    lease: str = Field(max_length=32)
    files: list[str] = Field(default_factory=list, max_length=5)


@app.post("/api/sync/result")
def finish_refresh(body: RefreshReceipt, request: Request):
    ingest_guard(request)
    files = set(body.files)
    expected = {"osv.json", "bank_operations.json", "creditors.json", "debtors.json", "loans.json"}
    if not files <= expected:
        raise HTTPException(status_code=422, detail="Неизвестный источник")
    status = "complete" if (expected - {"loans.json"}) <= files else ("partial" if files else "failed")
    with db.db() as conn:
        updated = conn.execute("""UPDATE finance_refresh SET state=?, files=?, lease=NULL
                                WHERE slot=1 AND job=? AND lease=? AND state='running'""",
                               (status, json.dumps(sorted(files)), body.job, body.lease))
        if not updated.rowcount:
            raise HTTPException(status_code=409, detail="Устаревшее подтверждение сборщика")
    return {"state": status}


@app.post("/api/sync")
def sync(request: Request, user: dict = Depends(require_owner)):
    csrf_guard(request)
    if remote_refresh_enabled():
        return JSONResponse(enqueue_refresh(), status_code=202)
    if not config.COLLECTORS_ENABLED:
        raise HTTPException(status_code=503, detail="Сборщик данных выключен на этом сервере")
    collectors = [
        ("osv", config.ROOT / "collector" / "kontur_osv.py"),
        ("bank", config.ROOT / "collector" / "kontur_bank.py"),
    ]
    results: dict[str, dict] = {}
    for name, path in collectors:
        if not path.exists():
            results[name] = {"ok": False, "error": "Коллектор не найден"}
            continue
        try:
            proc = subprocess.run(
                [sys.executable, str(path)],
                cwd=str(config.ROOT),
                capture_output=True,
                text=True,
                timeout=90,
            )
            results[name] = {
                "ok": proc.returncode == 0,
                "output": (proc.stdout or "")[-2000:],
                "error": (proc.stderr or "")[-1000:] if proc.returncode else "",
            }
        except subprocess.TimeoutExpired:
            results[name] = {"ok": False, "error": "Таймаут 90 секунд"}
    if not any(r.get("ok") for r in results.values()):
        db.audit(user["id"], "sync_failed", results, "app")
        raise HTTPException(status_code=502, detail="Не удалось синхронизировать данные. Проверьте сессию Контура.")
    matched = treasury.sync_matches()
    if matched:
        db.audit(user["id"], "treasury_auto_match", {"count": len(matched), "items": matched}, "app")
    db.audit(user["id"], "sync", {k: v.get("ok") for k, v in results.items()}, "app")
    return {"ok": True, "results": results, "matched": matched}


@app.post("/api/ingest/cash")
def ingest_cash(body: CashActualIn, request: Request):
    """Принимает подтверждённый банковский остаток от Mac-сборщика.
    ОСВ 51 не используется как текущий остаток: без этого файла платформа показывает «—».
    """
    ingest_guard(request)
    total = round(float(body.alfa) + float(body.vtb), 2)
    payload = {
        "as_of": body.as_of,
        "alfa": round(float(body.alfa), 2),
        "vtb": round(float(body.vtb), 2),
        "total": total,
        "source": body.source or "ingest",
        "note": "Подтверждённый остаток банка; ОСВ 51 может быть устаревшей.",
    }
    path = config.DATA_DIR / "cash_actual.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(__import__("json").dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return {"ok": True, "cash": payload}


# ---------- смены машинистов ----------
@app.get("/api/shifts/options")
def shifts_options(user: dict = Depends(current_user)):
    return shifts.options()


@app.get("/api/shifts")
def shifts_list(month: str = "", status: str = "", user: dict = Depends(current_user)):
    return {"items": shifts.list_shifts(user, month, status)}


@app.post("/api/shifts")
def shifts_create(body: ShiftIn, request: Request, user: dict = Depends(current_user)):
    csrf_guard(request)
    try:
        row = shifts.create_shift(user["id"], body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.audit(user["id"], "shift_create", {"id": row["id"], "date": row["work_date"], "hours": row["hours"]}, security.client_ip(request))
    return {"shift": row}


@app.patch("/api/shifts/{shift_id}")
def shifts_patch(shift_id: int, body: ShiftPatchIn, request: Request, user: dict = Depends(current_user)):
    csrf_guard(request)
    try:
        row = shifts.update_shift(shift_id, user, body.model_dump(exclude_unset=True))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.audit(user["id"], "shift_update", {"id": shift_id}, security.client_ip(request))
    return {"shift": row}


@app.delete("/api/shifts/{shift_id}")
def shifts_delete(shift_id: int, request: Request, user: dict = Depends(current_user)):
    csrf_guard(request)
    try:
        shifts.delete_shift(shift_id, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    db.audit(user["id"], "shift_delete", {"id": shift_id}, security.client_ip(request))
    return {"ok": True}


@app.post("/api/shifts/bulk")
def shifts_bulk(body: ShiftBulkIn, request: Request, user: dict = Depends(current_user)):
    csrf_guard(request)
    try:
        result = shifts.bulk_month(user, body.month, body.customer, body.project, body.object, body.machine, body.rows)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.audit(user["id"], "shift_bulk", {"month": body.month, **{k: result[k] for k in ("created", "updated", "skipped")}}, security.client_ip(request))
    return result


@app.post("/api/shifts/{shift_id}/decide")
def shifts_decide(shift_id: int, body: ShiftDecisionIn, request: Request, user: dict = Depends(require_editor)):
    csrf_guard(request)
    try:
        row = shifts.decide_shift(shift_id, body.decision, user)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    db.audit(user["id"], "shift_decide", {"id": shift_id, "decision": body.decision}, security.client_ip(request))
    return {"shift": row}


@app.post("/api/shifts/close-month")
def shifts_close(body: ShiftCloseIn, request: Request, user: dict = Depends(require_close)):
    csrf_guard(request)
    try:
        result = shifts.close_month(body.month, body.customer, body.contract, body.rate, body.vat_rate, body.base_salary, user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.audit(user["id"], "shift_close_month", {"month": body.month, "customer": body.customer, "total": result["esm7"]["total_amount"]}, security.client_ip(request))
    return result


# ---------- автопилот регулярных платежей ----------
@app.get("/api/autopilot")
def autopilot_get(user: dict = Depends(current_user)):
    return {
        "rules": autopay.list_rules(),
        "occurrences": autopay.list_occurrences(),
        "summary": autopay.summary(),
        "chain": [{"key": k, "label": v} for k, v in autopay.CHAIN],
        "dry_run": autopay.DRY_RUN,
        "bank_executor_ready": autopay.BANK_EXECUTOR_READY,
    }


@app.post("/api/autopilot/run")
def autopilot_run(request: Request, user: dict = Depends(require_editor)):
    csrf_guard(request)
    result = autopay.run_due()
    db.audit(user["id"], "autopilot_run", result, security.client_ip(request))
    return result


@app.post("/api/autopilot/rules/{rule_id}/contract")
def autopilot_contract(rule_id: int, body: AutopayContractIn, request: Request, user: dict = Depends(require_editor)):
    """Загружает PDF договора в data/contracts и привязывает к правилу.

    Это не платёж и не отправка. Файл проверяется по сигнатуре PDF.
    """
    csrf_guard(request)
    raw = body.content_b64.strip()
    try:
        data = base64.b64decode(raw, validate=True)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Некорректный base64")
    if not data.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="Нужен PDF-файл")
    if len(data) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="PDF больше 2 МБ")
    safe = "".join(ch for ch in body.filename if ch.isalnum() or ch in "._- ")[:120] or "contract.pdf"
    folder = config.DATA_DIR / "contracts"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"rule-{rule_id}-{safe}"
    path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    rule = autopay.verify_contract(rule_id, str(path), digest, user_id=user["id"])
    if not rule:
        raise HTTPException(status_code=404, detail="Правило не найдено")
    db.audit(user["id"], "autopilot_contract_upload", {"rule_id": rule_id, "filename": safe, "sha256": digest, "bytes": len(data)}, security.client_ip(request))
    return {"rule": rule, "file": str(path), "sha256": digest, "bytes": len(data)}


@app.post("/api/autopilot/rules/{rule_id}/verify")
def autopilot_verify(rule_id: int, body: AutopayVerifyIn, request: Request, user: dict = Depends(require_editor)):
    csrf_guard(request)
    rule = autopay.verify_contract(rule_id, body.doc_ref, body.doc_hash, user_id=user["id"])
    if not rule:
        raise HTTPException(status_code=404, detail="Правило не найдено")
    db.audit(user["id"], "autopilot_verify_contract", {"rule_id": rule_id, "doc_ref": body.doc_ref[:200]}, security.client_ip(request))
    return {"rule": rule}


@app.post("/api/autopilot/rules/{rule_id}/arm")
def autopilot_arm(rule_id: int, body: AutopayArmIn, request: Request, user: dict = Depends(require_editor)):
    csrf_guard(request)
    try:
        rule = autopay.arm_rule(rule_id, body.auto_pay, user_id=user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not rule:
        raise HTTPException(status_code=404, detail="Правило не найдено")
    db.audit(user["id"], "autopilot_arm", {"rule_id": rule_id, "auto_pay": body.auto_pay}, security.client_ip(request))
    return {"rule": rule, "bank_executor_ready": autopay.BANK_EXECUTOR_READY}


@app.post("/api/autopilot/rules/{rule_id}/balance")
def autopilot_balance(rule_id: int, body: AutopayBalanceIn, request: Request, user: dict = Depends(require_editor)):
    csrf_guard(request)
    rule = autopay.update_balance(rule_id, body.balance)
    if not rule:
        raise HTTPException(status_code=404, detail="Правило не найдено")
    db.audit(user["id"], "autopilot_balance", {"rule_id": rule_id, "balance": body.balance}, security.client_ip(request))
    return {"rule": rule}


@app.post("/api/autopilot/occurrences/{occ_id}/create")
def autopilot_create_occurrence(occ_id: int, request: Request, user: dict = Depends(require_editor)):
    csrf_guard(request)
    try:
        result = autopay.create_occurrence_request(occ_id, user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.audit(user["id"], "autopilot_occurrence_request", {"occurrence_id": occ_id}, security.client_ip(request))
    return result


# ---------- казначейство ----------
@app.get("/api/treasury")
def treasury_list(status: Optional[str] = None, user: dict = Depends(read_access)):
    # GET не меняет данные: автосверка выполняется после sync/ingest.
    matched = []
    items = db.list_payment_requests(status)
    attachments = {}
    with db.db() as conn:
        orders = {r["request_id"]: r for r in conn.execute("SELECT request_id,state,checked_at FROM alfa_orders")}
        for row in conn.execute("SELECT request_id,digest,filename FROM treasury_attachments ORDER BY rowid"):
            rid = row["request_id"]
            attachments.setdefault(rid, []).append(dict(name=row["filename"], url=f"/api/treasury/{rid}/invoice/{row['digest']}"))
    for item in items:
        order = orders.get(item["id"])
        item["alfa_order"] = order["state"] if order else None
        item["alfa_checked_at"] = order["checked_at"] if order else None
        item["attachments"] = attachments.get(item["id"], [])
    all_items = db.list_payment_requests()
    projects = sorted({str(x.get("project")) for x in all_items if x.get("project")})
    articles = sorted({str(x.get("expense_article")) for x in all_items if x.get("expense_article")})
    selected = treasury.selected_totals(all_items)
    return {
        "items": items,
        "alfa_payment_configured": alfa_payments.configured(),
        "summary": treasury.request_stats(all_items),
        "totals": treasury.payment_totals(all_items),
        "selected_count": selected["count"],
        "selected_total": selected["sum"],
        "bank": treasury.bank_summary(),
        "matched": matched,
        "projects": projects,
        "articles": articles,
    }


@app.get("/api/treasury/counterparties")
def treasury_counterparties(user: dict = Depends(current_user)):
    """Справочник контрагентов из прошлых заявок: для выбора поставщика и авто-заполнения ИНН/БИК/счёта."""
    items = db.list_counterparties()
    by_inn = {}
    for it in items:
        inn = (it.get("inn") or "").strip()
        if inn:
            by_inn.setdefault(inn, it)
    return {"items": items, "count": len(items)}


@app.post("/api/treasury/select")
def treasury_select(body: TreasurySelectIn, request: Request, user: dict = Depends(require_editor)):
    """Пометить выбранные заявки галочками (для реестра на оплату)."""
    csrf_guard(request)
    changed = db.set_payment_selected(body.ids, body.selected)
    all_items = db.list_payment_requests()
    selected = treasury.selected_totals(all_items)
    db.audit(
        user["id"], "treasury_select",
        {"selected": body.selected, "ids": body.ids[:200], "changed": changed},
        security.client_ip(request),
    )
    return {
        "ok": True,
        "changed": changed,
        "selected_count": selected["count"],
        "selected_total": selected["sum"],
        "totals": treasury.payment_totals(all_items),
    }


@app.post("/api/treasury")
def treasury_create(body: TreasuryIn, request: Request, user: dict = Depends(require_editor)):
    csrf_guard(request)
    data = body.model_dump()
    data["request_date"] = _treasury_date(body.request_date, date.today().isoformat())
    data["due_date"] = _treasury_date(body.due_date)
    data["counterparty"] = body.counterparty.strip()
    data["project"] = body.project.strip()
    data["expense_article"] = body.expense_article.strip()
    data["purpose"] = body.purpose.strip()
    created = db.create_payment_request(data, user["id"])
    db.audit(user["id"], "treasury_create", {"id": created["id"], "amount": created["amount"]}, security.client_ip(request))
    return {"request": created}


@app.post("/api/treasury/ingest")
def treasury_ingest(body: TreasuryIngestIn, request: Request):
    """Машинный импорт заявок из бота: заголовок X-Ingest-Token, идемпотентно по note."""
    ingest_guard(request)
    created = updated = skipped = 0
    errors: list[dict[str, str]] = []
    for it in body.items:
        data = it.model_dump()
        note = (data.get("note") or "").strip()
        if not note and data.get("external_id"):
            note = "bot:%s" % data["external_id"]
        data["note"] = note
        if not note:
            skipped += 1
            errors.append({"external_id": data.get("external_id", ""), "error": "note/external_id обязателен"})
            continue
        try:
            action, _req = db.ingest_payment_request(data)
        except ValueError as exc:
            skipped += 1
            errors.append({"external_id": data.get("external_id", ""), "error": str(exc)})
            continue
        if action == "created":
            created += 1
        else:
            updated += 1
    db.audit(None, "treasury_ingest", {"created": created, "updated": updated, "skipped": skipped, "source": body.source[:40]}, security.client_ip(request))
    return {"ok": True, "created": created, "updated": updated, "skipped": skipped, "errors": errors[:50]}


@app.patch("/api/treasury/{request_id}")
def treasury_update(request_id: int, body: TreasuryPatchIn, request: Request, user: dict = Depends(require_editor)):
    csrf_guard(request)
    existing = db.get_payment_request(request_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    data = body.model_dump(exclude_unset=True)
    if "request_date" in data:
        data["request_date"] = _treasury_date(data["request_date"], existing.get("request_date") or date.today().isoformat())
    if "due_date" in data:
        data["due_date"] = _treasury_date(data["due_date"])
    updated = db.update_payment_request(request_id, data)
    db.audit(user["id"], "treasury_update", {"id": request_id}, security.client_ip(request))
    return {"request": updated}


INVOICE_DIR = config.DATA_DIR / "invoices"
MAX_INVOICE_BYTES = 10 * 1024 * 1024
ALLOWED_INVOICE_EXT = {".pdf", ".jpg", ".jpeg", ".png", ".webp"}


def _save_invoice_file(req: dict, upload: UploadFile) -> str:
    """Сохранить скан/PDF счёта к заявке и вернуть URL для скачивания."""
    name = (upload.filename or "invoice.pdf").strip()
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_INVOICE_EXT:
        raise HTTPException(status_code=400, detail="Разрешены файлы PDF, JPG, PNG, WEBP")
    data = upload.file.read(MAX_INVOICE_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="Пустой файл")
    if len(data) > MAX_INVOICE_BYTES:
        raise HTTPException(status_code=413, detail="Файл больше 10 МБ")
    INVOICE_DIR.mkdir(parents=True, exist_ok=True)
    request_id = int(req["id"])
    digest = hashlib.sha256(data).hexdigest()
    url = f"/api/treasury/{request_id}/invoice/{digest}"
    with db.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT OR IGNORE INTO treasury_attachments VALUES(?,?,?,?)",
                     (request_id, digest, Path(name).name[:240], ext))
        ext = conn.execute("SELECT extension FROM treasury_attachments WHERE request_id=? AND digest=?",
                           (request_id, digest)).fetchone()[0]
        target = INVOICE_DIR / f"{request_id}-{digest}{ext}"
        with tempfile.NamedTemporaryFile(dir=INVOICE_DIR, delete=False) as tmp:
            tmp.write(data)
        os.replace(tmp.name, target)
        conn.execute("UPDATE payment_requests SET invoice_url=? WHERE id=? AND coalesce(invoice_url,'')=''",
                     (url, request_id))
    return url


@app.get("/api/treasury/{request_id}/invoice/{digest}")
def attached_invoice(request_id: int, digest: str, user: dict = Depends(current_user)):
    if user.get("role") not in {"owner","accountant","viewer"}:
        raise HTTPException(status_code=403)
    with db.db() as conn:
        row = conn.execute("SELECT filename,extension FROM treasury_attachments WHERE request_id=? AND digest=?",
                           (request_id,digest)).fetchone()
    if not row:
        raise HTTPException(status_code=404)
    return FileResponse(INVOICE_DIR/f"{request_id}-{digest}{row['extension']}", filename=row["filename"],
                        headers={"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"})


@app.post("/api/treasury/{request_id}/invoice")
def treasury_invoice_upload(request_id: int, request: Request, file: UploadFile = File(...),
                            user: dict = Depends(require_editor)):
    """Прикрепить файл счёта к заявке (PDF/фото), до 10 МБ."""
    csrf_guard(request)
    existing = db.get_payment_request(request_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    size = int(file.size or 0)
    url = _save_invoice_file(existing, file)
    db.audit(user["id"], "treasury_invoice_upload", {"id": request_id, "size": size}, security.client_ip(request))
    return {"ok": True, "invoice_url": url}


@app.post("/api/treasury/invoice-upload")
def treasury_invoice_upload_machine(request: Request, note: str = Form(...), file: UploadFile = File(...)):
    """Машинная загрузка счёта из бота: заголовок X-Ingest-Token + note заявки."""
    ingest_guard(request)
    existing = db.get_payment_request_by_note(note)
    if not existing:
        raise HTTPException(status_code=404, detail="Заявка с таким note не найдена")
    size = int(file.size or 0)
    url = _save_invoice_file(existing, file)
    db.audit(None, "treasury_invoice_upload_bot", {"id": existing["id"], "size": size, "note": note[:120]}, security.client_ip(request))
    return {"ok": True, "invoice_url": url}


@app.get("/api/treasury/{request_id}/invoice")
def treasury_invoice_download(request_id: int, user: dict = Depends(current_user)):
    """Скачать прикреплённый файл счёта."""
    if user.get("role") not in {"owner", "accountant", "viewer"}:
        raise HTTPException(status_code=403)
    existing = db.get_payment_request(request_id)
    if not existing or not existing.get("invoice_url"):
        raise HTTPException(status_code=404, detail="Файл не прикреплён")
    if existing["invoice_url"].startswith(f"/api/treasury/{request_id}/invoice/"):
        return attached_invoice(request_id, existing["invoice_url"].rsplit("/",1)[-1],user)
    for ext in ALLOWED_INVOICE_EXT:
        path = INVOICE_DIR / ("zrs-%d%s" % (request_id, ext))
        if path.exists():
            return FileResponse(path, filename="Счёт_З-%04d%s" % (request_id, ext))
    raise HTTPException(status_code=404, detail="Файл не найден")


@app.post("/api/treasury/{request_id}/alfa/{action}")
def alfa_order(request_id: int, action: str, request: Request, user: dict = Depends(require_owner)):
    csrf_guard(request)
    if action not in {"draft","status"}:
        raise HTTPException(status_code=404)
    try:
        result = alfa_payments.process(request_id, action == "draft")
    except (OSError, ValueError) as exc:
        detail = str(exc) if isinstance(exc, ValueError) else "Нет связи с платёжным API Альфы"
        raise HTTPException(status_code=409, detail=detail)
    db.audit(user["id"], "alfa_order_"+action, {"id":request_id,"state":result}, security.client_ip(request))
    return {"bank_status":result}


@app.post("/api/treasury/{request_id}/pay")
def treasury_pay(request_id: int, request: Request, user: dict = Depends(require_editor)):
    """Поставить заявку в очередь на реальную оплату (исполнитель — агент с банком)."""
    csrf_guard(request)
    existing = db.get_payment_request(request_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    if existing.get("status") != "pending":
        raise HTTPException(status_code=409, detail="Заявка уже не к оплате")
    if existing.get("pay_status") in {"queued", "in_progress", "paid"}:
        # Идемпотентно: повторное нажатие не дублирует заявку в очереди.
        return {"request": existing, "queued": False}
    try:
        updated = db.enqueue_payment(request_id, user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not updated:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    db.audit(
        user["id"], "treasury_pay_queued",
        {"id": request_id, "amount": existing.get("amount"), "counterparty": existing.get("counterparty")},
        security.client_ip(request),
    )
    return {"request": updated, "queued": True}


@app.post("/api/treasury/{request_id}/mark-paid")
def treasury_mark_paid(request_id: int, body: TreasuryPayIn, request: Request, user: dict = Depends(require_editor)):
    """Бухгалтерская отметка «оплачено вручную»: без очереди и без банка."""
    csrf_guard(request)
    existing = db.get_payment_request(request_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    if existing.get("status") == "paid":
        return {"request": existing}
    paid_at = _treasury_date(body.paid_at, date.today().isoformat())
    updated = db.set_payment_status(
        request_id, "paid", paid_at=paid_at, paid_amount=existing["amount"],
        paid_bank_doc_id=None, bank_number="вручную",
    )
    db.audit(user["id"], "treasury_pay_manual", {"id": request_id, "amount": existing["amount"]}, security.client_ip(request))
    return {"request": updated}


@app.post("/api/treasury/{request_id}/reject")
def treasury_reject(request_id: int, request: Request, user: dict = Depends(require_editor)):
    csrf_guard(request)
    existing = db.get_payment_request(request_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    updated = db.set_payment_status(request_id, "rejected")
    db.audit(user["id"], "treasury_reject", {"id": request_id}, security.client_ip(request))
    return {"request": updated}


@app.post("/api/treasury/{request_id}/restore")
def treasury_restore(request_id: int, request: Request, user: dict = Depends(require_editor)):
    csrf_guard(request)
    existing = db.get_payment_request(request_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    updated = db.set_payment_status(request_id, "pending")
    db.audit(user["id"], "treasury_restore", {"id": request_id}, security.client_ip(request))
    return {"request": updated}


@app.post("/api/treasury/{request_id}/delete")
def treasury_delete(request_id: int, request: Request, user: dict = Depends(require_owner)):
    csrf_guard(request)
    existing = db.get_payment_request(request_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    db.delete_payment_request(request_id)
    db.audit(user["id"], "treasury_delete", {"id": request_id}, security.client_ip(request))
    return {"ok": True}


@app.post("/api/treasury/match")
def treasury_match(request: Request, user: dict = Depends(require_editor)):
    csrf_guard(request)
    matched = treasury.sync_matches()
    if matched:
        db.audit(user["id"], "treasury_auto_match", {"count": len(matched), "items": matched}, security.client_ip(request))
    return {"matched": matched, "bank": treasury.bank_summary()}


@app.post("/api/treasury/sync")
def treasury_sync(request: Request, user: dict = Depends(require_editor)):
    csrf_guard(request)
    if not config.COLLECTORS_ENABLED:
        raise HTTPException(status_code=503, detail="Сборщик данных выключен на этом сервере")
    collector = config.ROOT / "collector" / "kontur_bank.py"
    if not collector.exists():
        raise HTTPException(status_code=500, detail="Коллектор банка не найден")
    try:
        proc = subprocess.run(
            [sys.executable, str(collector)],
            cwd=str(config.ROOT), capture_output=True, text=True, timeout=90,
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="Банк не ответил за 90 секунд")
    if proc.returncode != 0:
        db.audit(user["id"], "treasury_sync_failed", {"stderr": (proc.stderr or "")[-1000:]}, security.client_ip(request))
        raise HTTPException(status_code=502, detail="Не удалось обновить выписку. Проверьте сессию Контура.")
    matched = treasury.sync_matches()
    if matched:
        db.audit(user["id"], "treasury_auto_match", {"count": len(matched), "items": matched}, security.client_ip(request))
    db.audit(user["id"], "treasury_bank_sync", {"matched": len(matched)}, security.client_ip(request))
    return {"ok": True, "matched": matched, "bank": treasury.bank_summary(), "output": (proc.stdout or "")[-1000:]}


# ---------- очередь на реальную оплату для исполнителя (агент) ----------
# Авторизация — отдельный машинный токен X-Ingest-Token, без пользовательской сессии.
def _pay_queue_item(req: dict) -> dict:
    """Реквизиты заявки, которые нужны исполнителю для платежа в банке."""
    return {
        "id": req.get("id"),
        "number": req.get("number"),
        "request_date": req.get("request_date"),
        "due_date": req.get("due_date"),
        "amount": req.get("amount"),
        "counterparty": req.get("counterparty"),
        "inn": req.get("inn"),
        "purpose": req.get("purpose"),
        "project": req.get("project"),
        "expense_article": req.get("expense_article"),
        "invoice_number": req.get("invoice_number"),
        "invoice_url": req.get("invoice_url"),
        "pay_status": req.get("pay_status") or "none",
        "pay_requested_at": req.get("pay_requested_at"),
        "pay_requested_by_name": req.get("pay_requested_by_name"),
        "register_number": req.get("register_number"),
        "register_status": req.get("register_status"),
    }


@app.get("/api/pay-queue")
def pay_queue(request: Request):
    """Очередь оплаты: что исполнитель должен оплатить (queued + in_progress)."""
    ingest_guard(request)
    items = db.list_pay_queue()
    return {
        "items": [_pay_queue_item(x) for x in items],
        "count": len(items),
        "sum": round(sum(float(x.get("amount") or 0) for x in items), 2),
        "company": {"name": config.COMPANY, "inn": config.COMPANY_INN, "kpp": config.COMPANY_KPP},
    }


@app.post("/api/pay-queue/{request_id}/claim")
def pay_queue_claim(request_id: int, request: Request):
    """Исполнитель берёт заявку в работу: pay_status='in_progress'."""
    ingest_guard(request)
    try:
        updated = db.claim_payment(request_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not updated:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    db.audit(None, "pay_queue_claim", {"id": request_id, "number": updated.get("number")}, security.client_ip(request))
    return {"request": updated}


@app.post("/api/pay-queue/{request_id}/result")
def pay_queue_result(request_id: int, body: PayResultIn, request: Request):
    """Исполнитель возвращает результат: ok=true → оплачено, ok=false → ошибка."""
    ingest_guard(request)
    existing = db.get_payment_request(request_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    if body.ok and existing.get("pay_status") == "paid":
        return {"request": existing, "already": True}
    if existing.get("pay_status") not in {"queued", "in_progress"}:
        raise HTTPException(status_code=409, detail="Заявка не в очереди на оплату")
    updated = db.finish_payment(request_id, body.ok, body.error)
    if not updated:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    db.audit(
        None, "pay_queue_result",
        {"id": request_id, "number": existing.get("number"), "ok": body.ok,
         "error": (body.error or "")[:300]},
        security.client_ip(request),
    )
    return {"request": updated, "already": False}


# ---------- реестры на оплату (ЗРС) ----------
@app.post("/api/registers")
def register_create(body: RegisterIn, request: Request, user: dict = Depends(require_editor)):
    """Формирует реестр на оплату (новый документ РП-ГГГГ-NNNN) по выбранным заявкам."""
    csrf_guard(request)
    try:
        register = db.create_payment_register(body.ids, user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.audit(
        user["id"], "register_create",
        {"id": register["id"], "number": register["number"], "total": register["total"],
         "requests": [x.get("id") for x in register.get("items", [])]},
        security.client_ip(request),
    )
    return {"register": register}


@app.get("/api/registers")
def registers_list(status: Optional[str] = None, user: dict = Depends(read_access)):
    return {"items": db.list_payment_registers(status)}


@app.get("/api/registers/{register_id}")
def register_get(register_id: int, user: dict = Depends(current_user)):
    register = db.get_payment_register(register_id)
    if not register:
        raise HTTPException(status_code=404, detail="Реестр не найден")
    return {"register": register}


@app.post("/api/registers/{register_id}/decide")
def register_decide(register_id: int, body: RegisterDecideIn, request: Request,
                    user: dict = Depends(require_editor)):
    """Согласовать или отклонить реестр. Исполнение в банке — отдельный агент."""
    csrf_guard(request)
    try:
        register = db.decide_payment_register(register_id, body.decision, body.comment, user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not register:
        raise HTTPException(status_code=404, detail="Реестр не найден")
    db.audit(
        user["id"], "register_" + ("approve" if body.decision == "approve" else "reject"),
        {"id": register_id, "number": register["number"], "comment": body.comment[:500]},
        security.client_ip(request),
    )
    return {"register": register}


# ---------- приглашения ----------
def _public_base(request: Request) -> str:
    if config.PUBLIC_BASE_URL:
        return config.PUBLIC_BASE_URL
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
    if host.endswith(".trycloudflare.com"):
        scheme = "https"
    return (f"{scheme}://{host}" if host else str(request.base_url)).rstrip("/")


def _invite_public(row: dict) -> dict:
    now = datetime.now(timezone.utc).timestamp()
    if row.get("used_at"):
        status = "used"
    elif float(row.get("expires_at") or 0) <= now:
        status = "expired"
    else:
        status = "pending"
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row["name"],
        "role": row["role"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "used_at": row.get("used_at"),
        "created_by_name": row.get("created_by_name"),
        "status": status,
    }


@app.get("/api/invites")
def invites_list(user: dict = Depends(require_owner)):
    return {"items": [_invite_public(x) for x in db.list_invites()]}


@app.post("/api/invites")
def invite_create(body: InviteIn, request: Request, user: dict = Depends(require_owner)):
    csrf_guard(request)
    token = security.new_token()
    try:
        row = db.create_invite(
            body.email, body.name, body.role, security.token_hash(token),
            user["id"], config.INVITE_TTL_HOURS,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    url = f"{_public_base(request)}/invite#{token}"
    db.audit(user["id"], "invite_create", {"email": row["email"], "role": row["role"]}, security.client_ip(request))
    return {"invite": _invite_public(row), "url": url}


@app.delete("/api/invites/{invite_id}")
def invite_delete(invite_id: int, request: Request, user: dict = Depends(require_owner)):
    csrf_guard(request)
    if not db.delete_invite(invite_id):
        raise HTTPException(status_code=404, detail="Приглашение не найдено или уже использовано")
    db.audit(user["id"], "invite_delete", {"id": invite_id}, security.client_ip(request))
    return {"ok": True}


@app.post("/api/invite/info")
def invite_info(body: InviteTokenIn):
    row = db.get_invite_by_token_hash(security.token_hash(body.token))
    if not row:
        raise HTTPException(status_code=404, detail="Приглашение недействительно или истекло")
    return {"invite": {"email": row["email"], "name": row["name"], "role": row["role"], "expires_at": row["expires_at"]}}


@app.post("/api/invite/accept")
def invite_accept(body: InviteAcceptIn, request: Request):
    if request.headers.get("origin") and not security.same_origin(request):
        raise HTTPException(status_code=403, detail="Неверный origin")
    ip = security.client_ip(request)
    key = "invite:" + security.token_hash(body.token)[:12]
    if not security.login_allowed(ip, key):
        raise HTTPException(status_code=429, detail="Слишком много попыток. Повторите через 5 минут")
    row = db.get_invite_by_token_hash(security.token_hash(body.token))
    if not row:
        security.record_login_failure(ip, key)
        raise HTTPException(status_code=404, detail="Приглашение недействительно или истекло")
    try:
        user = db.accept_invite(int(row["id"]), body.password, body.name)
    except ValueError as exc:
        security.record_login_failure(ip, key)
        raise HTTPException(status_code=400, detail=str(exc))
    security.reset_login_failures(ip, key)
    db.audit(user["id"], "invite_accept", {"invite_id": row["id"], "email": user["email"]}, ip)
    return {"user": public_user(user)}


# ---------- пользователи ----------
@app.get("/api/users")
def users(user: dict = Depends(require_owner)):
    return {"items": db.list_users()}


@app.post("/api/users")
def create_user(body: UserCreateIn, request: Request, user: dict = Depends(require_owner)):
    csrf_guard(request)
    try:
        created = db.create_user(body.email, body.name, body.role, body.password, body.hourly_rate)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.audit(user["id"], "user_create", {"email": body.email, "role": body.role}, security.client_ip(request))
    return {"user": created}


@app.patch("/api/users/{user_id}")
def patch_user(user_id: int, body: UserPatchIn, request: Request, user: dict = Depends(require_owner)):
    csrf_guard(request)
    if user_id == user["id"] and body.is_active is False:
        raise HTTPException(status_code=400, detail="Нельзя отключить самого себя")
    if user_id == user["id"] and body.role and body.role != "owner":
        raise HTTPException(status_code=400, detail="Нельзя снять с себя роль владельца")
    target = db.get_user(user_id)
    if target and target.get("role") == "owner" and (
        (body.role is not None and body.role != "owner") or body.is_active is False
    ) and db.count_active_owners(exclude_id=user_id) == 0:
        raise HTTPException(status_code=400, detail="Нельзя оставить систему без владельца")
    try:
        updated = db.update_user(user_id, name=body.name, role=body.role, is_active=body.is_active, hourly_rate=body.hourly_rate)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not updated:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    db.audit(user["id"], "user_update", {"user_id": user_id, "role": body.role, "active": body.is_active}, security.client_ip(request))
    return {"user": updated}


@app.post("/api/users/{user_id}/password")
def reset_password(user_id: int, body: ChangePasswordIn, request: Request, user: dict = Depends(require_owner)):
    csrf_guard(request)
    if body.current:
        # Для сброса админом current не нужен; поле оставлено для совместимости.
        pass
    try:
        db.set_password(user_id, body.new, must_change=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.audit(user["id"], "user_password_reset", {"user_id": user_id}, security.client_ip(request))
    return {"ok": True}


# ---------- чат ----------
@app.get("/api/chat/threads")
def chat_threads(user: dict = Depends(current_user)):
    return {"items": db.list_threads(user["id"])}


@app.post("/api/chat/threads")
def chat_thread_create(body: ThreadIn, request: Request, user: dict = Depends(current_user)):
    csrf_guard(request)
    thread = db.create_thread(user["id"], body.title)
    return {"thread": thread}


@app.get("/api/chat/threads/{thread_id}")
def chat_thread(thread_id: int, user: dict = Depends(current_user)):
    thread = db.get_thread(user["id"], thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Диалог не найден")
    return {"thread": thread, "messages": db.list_messages(thread_id)}


@app.delete("/api/chat/threads/{thread_id}")
def chat_thread_delete(thread_id: int, request: Request, user: dict = Depends(current_user)):
    csrf_guard(request)
    if not db.delete_thread(user["id"], thread_id):
        raise HTTPException(status_code=404, detail="Диалог не найден")
    return {"ok": True}


@app.post("/api/chat/threads/{thread_id}/messages")
def chat_message(thread_id: int, body: MessageIn, request: Request, user: dict = Depends(current_user)):
    csrf_guard(request)
    thread = db.get_thread(user["id"], thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Диалог не найден")
    if not security.chat_allowed(user["id"]):
        raise HTTPException(status_code=429, detail="Лимит сообщений на час исчерпан")
    snapshot = data.build_snapshot()
    history = db.list_messages(thread_id, limit=50)
    db.add_message(thread_id, "user", body.content, {"mode": "user"})
    reply, mode = chat.answer(
        body.content,
        snapshot,
        [{"role": m["role"], "content": m["content"]} for m in history if m["role"] in {"user", "assistant"}],
    )
    db.add_message(thread_id, "assistant", reply, {"mode": mode})
    security.record_chat(user["id"])
    return {
        "reply": reply,
        "mode": mode,
        "ai_enabled": bool(config.AI_API_KEY),
        "messages": db.list_messages(thread_id, limit=50),
    }
