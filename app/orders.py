"""Заказы. Каждая операция — одна транзакция: ApiError внутри неё откатывает все изменения.

Строки блокируются (SELECT … FOR UPDATE) в одном порядке: пользователь → заказ → товары по id → промокод.
Поэтому параллельные запросы не продадут один остаток дважды и не попадут во взаимную блокировку.
"""

from collections import Counter
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import config
from app.db import OperationType, Order, OrderItem, Product, PromoCode, Session, User, UserOperation
from app.errors import ApiError, validation_error
from app.promo_codes import calculate_discount, is_usable
from app.security import CurrentUser
from generated.controllers import OrdersApi
from generated.models import (ErrorCode, OrderCreate, OrderItemRequest, OrderResponse, OrderStatus, OrderUpdate,
                              ProductStatus, UserRole)

ACTIVE_STATUSES = (OrderStatus.CREATED, OrderStatus.PAYMENT_PENDING)

# Модель состояний: из какого статуса в какие можно перейти
TRANSITIONS = {
    OrderStatus.CREATED: {OrderStatus.PAYMENT_PENDING, OrderStatus.CANCELED},
    OrderStatus.PAYMENT_PENDING: {OrderStatus.PAID, OrderStatus.CANCELED},
    OrderStatus.PAID: {OrderStatus.SHIPPED},
    OrderStatus.SHIPPED: {OrderStatus.COMPLETED},
    OrderStatus.COMPLETED: set(),
    OrderStatus.CANCELED: set(),
}

MAX_AMOUNT = Decimal("9999999999.99")      # DECIMAL(12,2)


# ------------------------------------------------------------------ общие шаги

async def lock_user(db: AsyncSession, user: CurrentUser) -> None:
    """Запросы одного пользователя идут по очереди: два параллельных POST не обойдут лимит."""
    if await db.scalar(select(User.id).where(User.id == user.id).with_for_update(key_share=True)) is None:
        raise ApiError(ErrorCode.TOKEN_INVALID, "Пользователь из токена не существует")


async def check_rate_limit(db: AsyncSession, user: CurrentUser, operation: OperationType) -> None:
    too_early = await db.scalar(
        select(func.max(UserOperation.created_at) > func.now() - config.ORDER_LIMIT)
        .where(UserOperation.user_id == user.id, UserOperation.operation_type == operation))
    if too_early:
        minutes = int(config.ORDER_LIMIT.total_seconds() // 60)
        raise ApiError(ErrorCode.ORDER_LIMIT_EXCEEDED, f"Операция доступна раз в {minutes} мин.",
                       {"operation": operation.value, "limit_minutes": minutes})


async def get_order(db: AsyncSession, user: CurrentUser, order_id: UUID, lock: bool = False) -> Order:
    order = await db.get(Order, order_id, with_for_update=lock)
    if order is None:
        raise ApiError(ErrorCode.ORDER_NOT_FOUND, "Заказ не найден", {"order_id": str(order_id)})
    if user.role != UserRole.ADMIN and order.user_id != user.id:
        raise ApiError(ErrorCode.ORDER_OWNERSHIP_VIOLATION, "Заказ принадлежит другому пользователю")
    return order


async def lock_products(db: AsyncSession, product_ids: set[UUID]) -> dict[UUID, Product]:
    rows = await db.scalars(select(Product).where(Product.id.in_(product_ids))
                            .order_by(Product.id).with_for_update())
    return {p.id: p for p in rows}


def release_stock(order: Order, products: dict[UUID, Product]) -> None:
    for item in order.items:
        products[item.product_id].stock += item.quantity


def reserve_stock(products: dict[UUID, Product], positions: list[OrderItemRequest]) -> list[OrderItem]:
    """Проверяет каталог и остатки, списывает остаток и фиксирует цены. Возвращает позиции заказа."""
    # Один товар может встретиться в нескольких позициях — остатка должно хватить на все вместе
    requested = Counter()
    for position in positions:
        requested[position.product_id] += position.quantity

    missing = [str(i) for i in requested if i not in products]
    if missing:
        raise ApiError(ErrorCode.PRODUCT_NOT_FOUND, "Товар не найден", {"product_ids": missing})
    inactive = [str(i) for i in requested if products[i].status != ProductStatus.ACTIVE]
    if inactive:
        raise ApiError(ErrorCode.PRODUCT_INACTIVE, "Товар недоступен для заказа", {"product_ids": inactive})
    shortage = [{"product_id": str(i), "requested": quantity, "available": products[i].stock}
                for i, quantity in requested.items() if products[i].stock < quantity]
    if shortage:
        raise ApiError(ErrorCode.INSUFFICIENT_STOCK, "Недостаточно товара на складе", {"products": shortage})

    for product_id, quantity in requested.items():
        products[product_id].stock -= quantity
    return [OrderItem(product_id=p.product_id, quantity=p.quantity, price_at_order=products[p.product_id].price)
            for p in positions]


def items_amount(items: list[OrderItem]) -> Decimal:
    amount = sum((item.price_at_order * item.quantity for item in items), Decimal(0))
    if amount > MAX_AMOUNT:
        raise validation_error("items", f"Order amount must be less than or equal to {MAX_AMOUNT}")
    return amount


async def lock_promo_code(db: AsyncSession, condition) -> PromoCode | None:
    return await db.scalar(select(PromoCode).where(condition).with_for_update())


def change_status(order: Order, new_status: OrderStatus) -> None:
    if new_status not in TRANSITIONS[order.status]:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION,
                       f"Переход {order.status.value} → {new_status.value} недопустим",
                       {"current_status": order.status.value, "requested_status": new_status.value})
    order.status = new_status


# ------------------------------------------------------------------ операции контракта

class OrdersHandler(OrdersApi):
    async def create_order(self, user: CurrentUser, body: OrderCreate) -> OrderResponse:
        async with Session.begin() as db:
            await lock_user(db, user)
            await check_rate_limit(db, user, OperationType.CREATE_ORDER)
            active = await db.scalar(select(Order.id).where(Order.user_id == user.id,
                                                            Order.status.in_(ACTIVE_STATUSES)))
            if active:
                raise ApiError(ErrorCode.ORDER_HAS_ACTIVE, "У пользователя уже есть активный заказ",
                               {"order_id": str(active)})

            products = await lock_products(db, {p.product_id for p in body.items})
            items = reserve_stock(products, body.items)
            amount, discount, promo = items_amount(items), Decimal(0), None

            if body.promo_code is not None:
                promo = await lock_promo_code(db, PromoCode.code == body.promo_code)
                if promo is None or not is_usable(promo):
                    raise ApiError(ErrorCode.PROMO_CODE_INVALID,
                                   "Промокод не найден, истёк, исчерпан или неактивен",
                                   {"promo_code": body.promo_code})
                if amount < promo.min_order_amount:
                    raise ApiError(ErrorCode.PROMO_CODE_MIN_AMOUNT, "Сумма заказа ниже минимальной для промокода",
                                   {"order_amount": float(amount), "min_order_amount": float(promo.min_order_amount)})
                discount = calculate_discount(promo, amount)
                promo.current_uses += 1

            order = Order(user_id=user.id, status=OrderStatus.CREATED, items=items,
                          promo_code_id=promo.id if promo else None,
                          total_amount=amount - discount, discount_amount=discount)
            db.add_all([order, UserOperation(user_id=user.id, operation_type=OperationType.CREATE_ORDER)])
        return OrderResponse.model_validate(order)

    async def get_order(self, user: CurrentUser, id: UUID) -> OrderResponse:
        async with Session() as db:
            return OrderResponse.model_validate(await get_order(db, user, id))

    async def update_order(self, user: CurrentUser, id: UUID, body: OrderUpdate) -> OrderResponse:
        async with Session.begin() as db:
            await lock_user(db, user)
            order = await get_order(db, user, id, lock=True)
            if order.status != OrderStatus.CREATED:
                raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "Изменить можно только заказ в статусе CREATED",
                               {"current_status": order.status.value})
            await check_rate_limit(db, user, OperationType.UPDATE_ORDER)

            products = await lock_products(db, {i.product_id for i in order.items}
                                           | {p.product_id for p in body.items})
            release_stock(order, products)
            order.items = reserve_stock(products, body.items)
            amount, discount = items_amount(order.items), Decimal(0)

            if order.promo_code_id is not None:
                promo = await lock_promo_code(db, PromoCode.id == order.promo_code_id)
                if is_usable(promo, own_use=1) and amount >= promo.min_order_amount:
                    discount = calculate_discount(promo, amount)
                else:      # промокод больше не применим: скидка снимается, использование возвращается
                    promo.current_uses -= 1
                    order.promo_code_id = None

            order.total_amount, order.discount_amount = amount - discount, discount
            order.updated_at = func.now()
            db.add(UserOperation(user_id=user.id, operation_type=OperationType.UPDATE_ORDER))
        return OrderResponse.model_validate(order)

    async def cancel_order(self, user: CurrentUser, id: UUID) -> OrderResponse:
        async with Session.begin() as db:
            order = await get_order(db, user, id, lock=True)
            change_status(order, OrderStatus.CANCELED)
            release_stock(order, await lock_products(db, {i.product_id for i in order.items}))
            if order.promo_code_id is not None:
                promo = await lock_promo_code(db, PromoCode.id == order.promo_code_id)
                promo.current_uses -= 1
        return OrderResponse.model_validate(order)
