"""Подключение к PostgreSQL и таблицы. Схему создаёт Flyway (migrations/), здесь только маппинг."""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import DateTime, Enum, FetchedValue, ForeignKey, Numeric
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app import config
from generated.models import DiscountType, OrderStatus, ProductStatus, UserRole

engine = create_async_engine(config.DATABASE_URL, pool_size=10)
Session = async_sessionmaker(engine, expire_on_commit=False)


class OperationType(StrEnum):
    CREATE_ORDER = "CREATE_ORDER"
    UPDATE_ORDER = "UPDATE_ORDER"


class Base(DeclarativeBase):
    # значения, которые проставила БД (id, created_at, updated_at), сразу читаются через RETURNING
    __mapper_args__ = {"eager_defaults": True}
    type_annotation_map = {
        Decimal: Numeric(12, 2),
        datetime: DateTime(timezone=True),
        UserRole: Enum(UserRole, name="user_role"),
        ProductStatus: Enum(ProductStatus, name="product_status"),
        OrderStatus: Enum(OrderStatus, name="order_status"),
        DiscountType: Enum(DiscountType, name="discount_type"),
        OperationType: Enum(OperationType, name="operation_type"),
    }


def primary_key() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, server_default=FetchedValue())


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = primary_key()
    username: Mapped[str]
    password_hash: Mapped[str]
    role: Mapped[UserRole]
    created_at: Mapped[datetime] = mapped_column(server_default=FetchedValue())


class Product(Base):
    __tablename__ = "products"

    id: Mapped[uuid.UUID] = primary_key()
    name: Mapped[str]
    description: Mapped[str | None]
    price: Mapped[Decimal]
    stock: Mapped[int]
    category: Mapped[str]
    status: Mapped[ProductStatus]
    seller_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=FetchedValue())
    updated_at: Mapped[datetime] = mapped_column(server_default=FetchedValue(), server_onupdate=FetchedValue())


class PromoCode(Base):
    __tablename__ = "promo_codes"

    id: Mapped[uuid.UUID] = primary_key()
    code: Mapped[str]
    discount_type: Mapped[DiscountType]
    discount_value: Mapped[Decimal]
    min_order_amount: Mapped[Decimal]
    max_uses: Mapped[int]
    current_uses: Mapped[int] = mapped_column(server_default=FetchedValue())
    valid_from: Mapped[datetime]
    valid_until: Mapped[datetime]
    active: Mapped[bool]


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[uuid.UUID] = primary_key()
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    quantity: Mapped[int]
    price_at_order: Mapped[Decimal]


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[uuid.UUID] = primary_key()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[OrderStatus]
    promo_code_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("promo_codes.id"))
    total_amount: Mapped[Decimal]
    discount_amount: Mapped[Decimal]
    created_at: Mapped[datetime] = mapped_column(server_default=FetchedValue())
    updated_at: Mapped[datetime] = mapped_column(server_default=FetchedValue(), server_onupdate=FetchedValue())
    items: Mapped[list[OrderItem]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class UserOperation(Base):
    __tablename__ = "user_operations"

    id: Mapped[uuid.UUID] = primary_key()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    operation_type: Mapped[OperationType]
    created_at: Mapped[datetime] = mapped_column(server_default=FetchedValue())
