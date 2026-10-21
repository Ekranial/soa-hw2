"""Создание промокодов и правила их применения к заказу."""

from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.exc import IntegrityError

from app.db import PromoCode, Session
from app.errors import ApiError, validation_error
from app.security import CurrentUser
from generated.controllers import PromoCodesApi
from generated.models import DiscountType, ErrorCode, PromoCodeCreate, PromoCodeResponse

MAX_PERCENTAGE = Decimal(70)


def is_usable(promo: PromoCode, own_use: int = 0) -> bool:
    """Промокод активен, не исчерпан и действует сейчас.

    own_use=1 при обновлении заказа: промокод уже занят этим же заказом, и своё
    использование не должно считаться чужим.
    """
    return (promo.active
            and promo.current_uses - own_use < promo.max_uses
            and promo.valid_from <= datetime.now(timezone.utc) <= promo.valid_until)


def calculate_discount(promo: PromoCode, amount: Decimal) -> Decimal:
    if promo.discount_type == DiscountType.FIXED_AMOUNT:
        return min(promo.discount_value, amount)
    # Скидка больше 70% не применяется: по заданию «в ином случае цена 100%»
    if promo.discount_value > MAX_PERCENTAGE:
        return Decimal(0)
    return (amount * promo.discount_value / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)


class PromoCodesHandler(PromoCodesApi):
    async def create_promo_code(self, user: CurrentUser, body: PromoCodeCreate) -> PromoCodeResponse:
        if body.valid_from >= body.valid_until:
            raise validation_error("valid_until", "Must be later than valid_from")
        if body.discount_type == DiscountType.PERCENTAGE and body.discount_value > 100:
            raise validation_error("discount_value", "Percentage must be less than or equal to 100")
        promo = PromoCode(**body.model_dump())
        try:
            async with Session.begin() as db:
                db.add(promo)
        except IntegrityError:      # UNIQUE (code)
            raise ApiError(ErrorCode.PROMO_CODE_ALREADY_EXISTS, f"Промокод {body.code} уже существует") from None
        return PromoCodeResponse.model_validate(promo)
