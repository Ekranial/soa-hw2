"""Единый формат ошибок: любой сбой превращается в ErrorResponse из контракта."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException

from generated.models import ErrorCode, ErrorResponse

HTTP_STATUS = {
    ErrorCode.VALIDATION_ERROR: 400,
    ErrorCode.TOKEN_EXPIRED: 401,
    ErrorCode.TOKEN_INVALID: 401,
    ErrorCode.REFRESH_TOKEN_INVALID: 401,
    ErrorCode.INVALID_CREDENTIALS: 401,
    ErrorCode.ACCESS_DENIED: 403,
    ErrorCode.ORDER_OWNERSHIP_VIOLATION: 403,
    ErrorCode.PRODUCT_NOT_FOUND: 404,
    ErrorCode.ORDER_NOT_FOUND: 404,
    ErrorCode.ENDPOINT_NOT_FOUND: 404,
    ErrorCode.METHOD_NOT_ALLOWED: 405,
    ErrorCode.PRODUCT_INACTIVE: 409,
    ErrorCode.ORDER_HAS_ACTIVE: 409,
    ErrorCode.INVALID_STATE_TRANSITION: 409,
    ErrorCode.INSUFFICIENT_STOCK: 409,
    ErrorCode.USER_ALREADY_EXISTS: 409,
    ErrorCode.PROMO_CODE_ALREADY_EXISTS: 409,
    ErrorCode.PROMO_CODE_INVALID: 422,
    ErrorCode.PROMO_CODE_MIN_AMOUNT: 422,
    ErrorCode.ORDER_LIMIT_EXCEEDED: 429,
    ErrorCode.INTERNAL_ERROR: 500,
}


class ApiError(Exception):
    """Ошибка с кодом из каталога. Внутри транзакции приводит к её откату."""

    def __init__(self, code: ErrorCode, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details


def validation_error(field: str, message: str) -> ApiError:
    """Нарушение, которое нельзя выразить в OpenAPI (например, valid_from < valid_until)."""
    return ApiError(ErrorCode.VALIDATION_ERROR, "Ошибка валидации входных данных",
                    {"errors": [{"field": field, "message": message}]})


def to_response(error: ApiError) -> JSONResponse:
    body = ErrorResponse(error_code=error.code, message=error.message, details=error.details)
    return JSONResponse(body.model_dump(mode="json", exclude_none=True), HTTP_STATUS[error.code])


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def on_api_error(_: Request, exc: ApiError):
        return to_response(exc)

    @app.exception_handler(RequestValidationError)
    async def on_validation_error(_: Request, exc: RequestValidationError):
        # loc = ("body", "items", 0, "quantity") → "items.0.quantity"
        errors = [{"field": ".".join(map(str, e["loc"][1:])) or str(e["loc"][0]), "message": e["msg"]}
                  for e in exc.errors()]
        return to_response(ApiError(ErrorCode.VALIDATION_ERROR, "Ошибка валидации входных данных",
                                    {"errors": errors}))

    @app.exception_handler(HTTPException)
    async def on_http_error(_: Request, exc: HTTPException):
        # Ошибки самого фреймворка: неизвестный путь, метод или тело, которое не удалось прочитать
        if exc.status_code == 400:
            return to_response(validation_error("body", str(exc.detail)))
        code = ErrorCode.METHOD_NOT_ALLOWED if exc.status_code == 405 else ErrorCode.ENDPOINT_NOT_FOUND
        response = to_response(ApiError(code, str(exc.detail)))
        response.headers.update(exc.headers or {})      # Allow для 405
        return response

    @app.exception_handler(DBAPIError)
    async def on_db_error(_: Request, exc: DBAPIError):
        # Класс 22 — PostgreSQL не принял само значение, например строку с нулевым символом
        if str(getattr(exc.orig, "sqlstate", "")).startswith("22"):
            return to_response(validation_error("request", "Value cannot be stored"))
        raise exc
