FROM python:3.12-slim

WORKDIR /app

# Utilidades de sistema para healthcheck
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Dependencias
COPY src/frontend/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Código de ByteTicket en /app (los tests se montan en /app/tests desde Compose)
COPY src/frontend /app
# Configuración compartida de Ruff (fuente única en la raíz del repo)
COPY pyproject.toml /app/pyproject.toml

ENV PYTHONPATH="/app"
ENV PORT=8080
ENV SERVICE_NAME=web

EXPOSE 8080

ENV WEB_WORKERS=2

# Múltiples workers Gunicorn (ADR 015): el lock de renovación del access token es distribuido en Redis
# (SET NX EX + liberación atómica WATCH/MULTI/EXEC), garantizando una sola rotación del refresh token
# por sesión incluso entre procesos distintos.
CMD ["sh", "-c", "exec gunicorn --workers \"${WEB_WORKERS:-2}\" --threads 4 --bind 0.0.0.0:8080 \"web_app:create_app()\""]
