FROM python:3.12-slim

WORKDIR /workspace

# Herramientas de calidad y testing (espejo del job Run Tests en .github/workflows/pr-pipeline.yml)
RUN pip install --no-cache-dir \
    ruff \
    import-linter \
    openapi-spec-validator \
    pyyaml \
    pytest \
    pytest-cov \
    pytest-asyncio \
    httpx

# Dependencias de los 5 servicios backend + frontend (para lint-imports y suite completa)
COPY src/backend/gateway/requirements.txt /tmp/req-gateway.txt
COPY src/backend/identity/requirements.txt /tmp/req-identity.txt
COPY src/backend/catalog/requirements.txt /tmp/req-catalog.txt
COPY src/backend/ticketing/requirements.txt /tmp/req-ticketing.txt
COPY src/backend/payments/requirements.txt /tmp/req-payments.txt
COPY src/backend/recommendation/requirements.txt /tmp/req-recommendation.txt
COPY src/backend/waiting_room/requirements.txt /tmp/req-waiting-room.txt
COPY src/frontend/requirements.lock /tmp/req-frontend.lock

RUN pip install --no-cache-dir \
    -r /tmp/req-gateway.txt \
    -r /tmp/req-identity.txt \
    -r /tmp/req-catalog.txt \
    -r /tmp/req-ticketing.txt \
    -r /tmp/req-payments.txt \
    -r /tmp/req-recommendation.txt \
    -r /tmp/req-waiting-room.txt \
    && pip install --no-cache-dir --only-binary :all: --require-hashes -r /tmp/req-frontend.lock \
    && rm -f /tmp/req-*.txt /tmp/req-*.lock

CMD ["sh", "-c", "set -e && echo '==> Ruff' && ruff check . && echo '==> Import Linter' && PYTHONPATH=src/backend/gateway:src/backend/identity:src/backend/catalog:src/backend/ticketing:src/backend/payments:src/backend/recommendation:src/backend/waiting_room:src/frontend lint-imports && echo '==> Contratos OpenAPI' && openapi-spec-validator docs/api/identity.openapi.yaml && openapi-spec-validator docs/api/catalog.openapi.yaml && openapi-spec-validator docs/api/ticketing.openapi.yaml && openapi-spec-validator docs/api/payments.openapi.yaml && openapi-spec-validator docs/api/recommendation.openapi.yaml && openapi-spec-validator docs/api/waiting-room.openapi.yaml && echo '==> Suite Backend (pytest)' && PYTHONPATH=src/backend/gateway:src/backend/identity:src/backend/catalog:src/backend/ticketing:src/backend/payments:src/backend/recommendation:src/backend/waiting_room:src/backend/tests pytest"]
