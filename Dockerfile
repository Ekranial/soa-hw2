# Кодогенерация из openapi/openapi.yaml встроена в сборку образа.
# Одной командой положить сгенерированный код в ./generated (для просмотра и IDE):
#   docker build --target generated --output generated .

# ---------- 1. Контроллеры (fastapi-code-generator + codegen/templates) ----------
FROM python:3.12-slim AS controllers
WORKDIR /build
COPY codegen/requirements-controllers.txt .
RUN pip install --no-cache-dir -q -r requirements-controllers.txt
COPY codegen/templates ./templates
COPY openapi/openapi.yaml .
RUN fastapi-codegen --input openapi.yaml --output out --template-dir templates --disable-timestamp

# ---------- 2. DTO (datamodel-code-generator) ----------
FROM python:3.12-slim AS models
WORKDIR /build
COPY codegen/requirements-models.txt .
RUN pip install --no-cache-dir -q -r requirements-models.txt
COPY openapi/openapi.yaml .
RUN datamodel-codegen --input openapi.yaml --input-file-type openapi --output models.py \
        --output-model-type pydantic_v2.BaseModel --base-class app.contract.ContractModel \
        --target-python-version 3.12 --field-constraints --use-annotated --use-union-operator \
        --strict-nullable --strict-types str int bool --use-decimal-for-multiple-of \
        --set-default-enum-member --formatters black isort --disable-timestamp

# ---------- 3. Только сгенерированный код ----------
FROM scratch AS generated
COPY --from=controllers /build/out/controllers.py /
COPY --from=models /build/models.py /

# ---------- 4. Приложение ----------
FROM python:3.12-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -q -r requirements.txt
COPY openapi/openapi.yaml ./openapi/
COPY --from=generated / ./generated/
COPY app/ ./app/
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
