"""Контракт openapi/openapi.yaml во время работы сервиса: базовый класс DTO и роли операций."""

from decimal import Decimal
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationInfo, field_validator

SPEC = yaml.safe_load(Path("openapi/openapi.yaml").read_text(encoding="utf-8"))

# operationId → роли из x-roles. Матрица доступа описана в контракте, в коде её копии нет
ROLES: dict[str, set[str]] = {
    operation["operationId"]: set(operation["x-roles"])
    for path in SPEC["paths"].values()
    for operation in path.values()
    if isinstance(operation, dict) and "x-roles" in operation
}


class ContractModel(BaseModel):
    """Базовый класс всех сгенерированных DTO (флаг --base-class).

    В контракте деньги — это number. Pydantic по умолчанию принимает Decimal и строкой,
    а в JSON пишет его строкой, поэтому оба случая приведены к контракту здесь.
    """

    model_config = ConfigDict(from_attributes=True, json_encoders={Decimal: float})

    @field_validator("*", mode="before")
    @classmethod
    def _decimal_must_be_number(cls, value, info: ValidationInfo):
        if cls.model_fields[info.field_name].annotation is Decimal and isinstance(value, (str, bool)):
            raise ValueError("Input should be a valid number")
        return value
