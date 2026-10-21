"""Регистрация, вход, обновление access-токена."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import config
from app.db import Session, User
from app.errors import ApiError
from app.security import (create_access_token, create_refresh_token, hash_password, read_refresh_token,
                          verify_password)
from generated.controllers import AuthApi
from generated.models import (AccessTokenResponse, ErrorCode, LoginRequest, RefreshRequest, RegisterRequest,
                              RegisterRole, TokenPairResponse, UserResponse, UserRole)

EXPIRES_IN = int(config.ACCESS_TOKEN_TTL.total_seconds())


class AuthHandler(AuthApi):
    async def register(self, body: RegisterRequest) -> UserResponse:
        role = UserRole((body.role or RegisterRole.USER).value)
        user = User(username=body.username, password_hash=hash_password(body.password), role=role)
        try:
            async with Session.begin() as db:
                db.add(user)
        except IntegrityError:      # UNIQUE (username)
            raise ApiError(ErrorCode.USER_ALREADY_EXISTS, f"Логин {body.username} занят") from None
        return UserResponse.model_validate(user)

    async def login(self, body: LoginRequest) -> TokenPairResponse:
        async with Session() as db:
            user = await db.scalar(select(User).where(User.username == body.username))
        if user is None or not verify_password(user.password_hash, body.password):
            raise ApiError(ErrorCode.INVALID_CREDENTIALS, "Неверный логин или пароль")
        return TokenPairResponse(access_token=create_access_token(user.id, user.role),
                                 refresh_token=create_refresh_token(user.id),
                                 token_type="Bearer", expires_in=EXPIRES_IN)

    async def refresh_token(self, body: RefreshRequest) -> AccessTokenResponse:
        user_id = read_refresh_token(body.refresh_token)
        async with Session() as db:
            user = await db.get(User, user_id)      # роль берётся актуальная, из БД
        if user is None:
            raise ApiError(ErrorCode.REFRESH_TOKEN_INVALID, "Пользователь не найден")
        return AccessTokenResponse(access_token=create_access_token(user.id, user.role),
                                   token_type="Bearer", expires_in=EXPIRES_IN)


async def ensure_admin() -> None:
    """Создаёт администратора при старте, если его ещё нет."""
    async with Session.begin() as db:
        if await db.scalar(select(User).where(User.username == config.ADMIN_USERNAME)) is None:
            db.add(User(username=config.ADMIN_USERNAME, password_hash=hash_password(config.ADMIN_PASSWORD),
                        role=UserRole.ADMIN))
