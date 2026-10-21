"""Сборка приложения: сгенерированные контроллеры + реализации из app/."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.auth import AuthHandler, ensure_admin
from app.contract import SPEC
from app.errors import register_error_handlers
from app.orders import OrdersHandler
from app.products import ProductsHandler
from app.promo_codes import PromoCodesHandler
from app.request_log import log_requests
from app.security import authorize
from generated import controllers


@asynccontextmanager
async def lifespan(_: FastAPI):
    await ensure_admin()
    yield


app = FastAPI(title="Marketplace API", lifespan=lifespan)
app.openapi = lambda: SPEC      # Swagger UI (/docs) показывает сам контракт, а не схему, собранную из кода

app.middleware("http")(log_requests)
register_error_handlers(app)

app.include_router(controllers.auth_router(AuthHandler(), authorize))
app.include_router(controllers.products_router(ProductsHandler(), authorize))
app.include_router(controllers.orders_router(OrdersHandler(), authorize))
app.include_router(controllers.promocodes_router(PromoCodesHandler(), authorize))
