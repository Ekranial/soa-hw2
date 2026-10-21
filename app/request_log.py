"""Middleware: один JSON-лог на каждый запрос и заголовок X-Request-Id в ответе."""

import json
import sys
import time
import traceback
import uuid
from datetime import datetime, timezone

from fastapi import Request

from app.errors import ApiError, to_response
from generated.models import ErrorCode

MUTATING_METHODS = {"POST", "PUT", "DELETE"}
SENSITIVE_FIELDS = {"password", "access_token", "refresh_token"}


def mask(value):
    """Заменяет чувствительные поля на *** на любой вложенности."""
    if isinstance(value, dict):
        return {k: "***" if k in SENSITIVE_FIELDS else mask(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v) for v in value]
    return value


def parse_body(raw: bytes):
    if not raw:
        return None
    try:
        return mask(json.loads(raw))
    except (ValueError, RecursionError):
        return "<не JSON>"      # содержимое не пишем: в нём мог быть пароль


async def log_requests(request: Request, call_next):
    request_id = str(uuid.uuid4())
    timestamp = datetime.now(timezone.utc).isoformat()
    started = time.perf_counter()
    body = await request.body() if request.method in MUTATING_METHODS else None

    error = None
    try:
        response = await call_next(request)
    except Exception:  # noqa: BLE001 — непредвиденная ошибка: клиенту единый формат, подробности в лог
        error = traceback.format_exc()
        response = to_response(ApiError(ErrorCode.INTERNAL_ERROR, "Внутренняя ошибка сервиса"))
    response.headers["X-Request-Id"] = request_id

    entry = {
        "request_id": request_id,
        "method": request.method,
        "endpoint": request.url.path,
        "status_code": response.status_code,
        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        "user_id": getattr(request.state, "user_id", None),
        "timestamp": timestamp,
    }
    if request.method in MUTATING_METHODS:
        entry["request_body"] = parse_body(body)
    if error:
        entry["error"] = error
    print(json.dumps(entry, ensure_ascii=False), file=sys.stdout, flush=True)
    return response
