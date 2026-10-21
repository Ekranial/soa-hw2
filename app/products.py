"""CRUD товаров. SELLER управляет только своими товарами, ADMIN — любыми."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Product, Session
from app.errors import ApiError
from app.security import CurrentUser
from generated.controllers import ProductsApi
from generated.models import (ErrorCode, ProductCreate, ProductPageResponse, ProductResponse, ProductStatus,
                              ProductUpdate, UserRole)


def not_found(product_id: UUID) -> ApiError:
    return ApiError(ErrorCode.PRODUCT_NOT_FOUND, "Товар не найден", {"product_id": str(product_id)})


async def get_managed_product(db: AsyncSession, user: CurrentUser, product_id: UUID) -> Product:
    """Товар под блокировкой строки, если пользователь вправе его менять."""
    product = await db.get(Product, product_id, with_for_update=True)
    if product is None:
        raise not_found(product_id)
    if user.role != UserRole.ADMIN and product.seller_id != user.id:
        raise ApiError(ErrorCode.ACCESS_DENIED, "Товар принадлежит другому продавцу")
    return product


class ProductsHandler(ProductsApi):
    async def create_product(self, user: CurrentUser, body: ProductCreate) -> ProductResponse:
        product = Product(**body.model_dump(), seller_id=user.id)
        try:
            async with Session.begin() as db:
                db.add(product)
        except IntegrityError:      # FK seller_id: пользователя из токена больше нет в БД
            raise ApiError(ErrorCode.TOKEN_INVALID, "Пользователь из токена не существует") from None
        return ProductResponse.model_validate(product)

    async def get_product(self, user: CurrentUser, id: UUID) -> ProductResponse:
        async with Session() as db:
            product = await db.get(Product, id)
        if product is None:
            raise not_found(id)
        return ProductResponse.model_validate(product)

    async def list_products(self, user: CurrentUser, page: int, size: int, status: ProductStatus | None,
                            category: str | None) -> ProductPageResponse:
        filters = []
        if status is not None:
            filters.append(Product.status == status)
        if category is not None:
            filters.append(Product.category == category)
        async with Session() as db:
            total = await db.scalar(select(func.count()).select_from(Product).where(*filters))
            # id вторым ключом сортировки: порядок строк между страницами не меняется
            products = await db.scalars(select(Product).where(*filters)
                                        .order_by(Product.created_at, Product.id)
                                        .offset(page * size).limit(size))
            items = [ProductResponse.model_validate(p) for p in products]
        return ProductPageResponse(items=items, totalElements=total, page=page, size=size)

    async def update_product(self, user: CurrentUser, id: UUID, body: ProductUpdate) -> ProductResponse:
        async with Session.begin() as db:
            product = await get_managed_product(db, user, id)
            for field, value in body.model_dump().items():
                setattr(product, field, value)
        return ProductResponse.model_validate(product)

    async def delete_product(self, user: CurrentUser, id: UUID) -> None:
        async with Session.begin() as db:
            product = await get_managed_product(db, user, id)
            product.status = ProductStatus.ARCHIVED
