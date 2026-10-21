"""JWT-токены, хеширование паролей и проверка доступа к операциям."""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app import config
from app.contract import ROLES
from app.errors import ApiError
from generated.models import ErrorCode, UserRole

ACCESS, REFRESH = "access", "refresh"

_hasher = PasswordHasher()


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    role: UserRole


# ---------------------------------------------------------------- пароли

def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


# ---------------------------------------------------------------- токены

def _create_token(user_id: uuid.UUID, token_type: str, ttl: timedelta, **claims) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": str(user_id), "type": token_type, "iat": now, "exp": now + ttl, **claims},
                      config.JWT_SECRET, algorithm="HS256")


def create_access_token(user_id: uuid.UUID, role: UserRole) -> str:
    return _create_token(user_id, ACCESS, config.ACCESS_TOKEN_TTL, role=role.value)


def create_refresh_token(user_id: uuid.UUID) -> str:
    return _create_token(user_id, REFRESH, config.REFRESH_TOKEN_TTL)


def _decode(token: str, token_type: str) -> dict:
    claims = jwt.decode(token, config.JWT_SECRET, algorithms=["HS256"],
                        options={"require": ["sub", "type", "exp"]})
    if claims["type"] != token_type:      # refresh-токен нельзя использовать вместо access и наоборот
        raise jwt.InvalidTokenError("wrong token type")
    return claims


def read_access_token(token: str) -> CurrentUser:
    try:
        claims = _decode(token, ACCESS)
        return CurrentUser(uuid.UUID(claims["sub"]), UserRole(claims["role"]))
    except jwt.ExpiredSignatureError:
        raise ApiError(ErrorCode.TOKEN_EXPIRED, "Срок действия access-токена истёк") from None
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise ApiError(ErrorCode.TOKEN_INVALID, "Access-токен невалиден") from None


def read_refresh_token(token: str) -> uuid.UUID:
    try:
        return uuid.UUID(_decode(token, REFRESH)["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise ApiError(ErrorCode.REFRESH_TOKEN_INVALID, "Refresh-токен невалиден или просрочен") from None


# ---------------------------------------------------------------- доступ

def authorize(operation_id: str):
    """Зависимость для операции контракта: проверяет токен и роль. Допущенные роли берутся из x-roles."""
    allowed = ROLES[operation_id]

    async def dependency(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False)),
    ) -> CurrentUser:
        if credentials is None:
            raise ApiError(ErrorCode.TOKEN_INVALID, "Нужен заголовок Authorization: Bearer <access-токен>")
        user = read_access_token(credentials.credentials)
        request.state.user_id = str(user.id)          # для лога запроса
        if user.role.value not in allowed:
            raise ApiError(ErrorCode.ACCESS_DENIED, f"Операция недоступна для роли {user.role.value}")
        return user

    return dependency
