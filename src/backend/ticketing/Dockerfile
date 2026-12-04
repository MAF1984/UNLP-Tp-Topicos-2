FROM python:3.12-slim

WORKDIR /app

# Utilidades de sistema para healthcheck
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Dependencias
COPY src/backend/ticketing/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Código del servicio en /app (los tests se montan en /app/tests desde Compose)
COPY src/backend/ticketing /app
# Contrato OpenAPI centralizado en docs/api/
COPY docs/api/ticketing.openapi.yaml /app/openapi.yaml
# Configuración compartida de Ruff (fuente única en la raíz del repo)
COPY pyproject.toml /app/pyproject.toml

ENV PYTHONPATH="/app"
ENV PORT=8000
ENV SERVICE_NAME=ticketing

EXPOSE 8000

# Migra su esquema antes de atender (rol limitado de DATABASE_URL, ADR 001); si falla, el servicio no arranca
CMD ["sh", "-c", "alembic upgrade head && exec python -m uvicorn ticketing_app.main:app --host 0.0.0.0 --port 8000"]
