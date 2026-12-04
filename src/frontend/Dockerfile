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

# Un solo worker, a propósito (design 04-web, decisión 3): el lock que serializa el refresh del access token es un
# threading.Lock en memoria y solo protege a los hilos de un mismo proceso. Con varios workers dos requests de la
# misma sesión podrían rotar el refresh token a la vez, y su reutilización revoca toda la familia (ADR 010).
# Mover la sesión a Redis resuelve el almacenamiento, no ese lock. Varios workers exigen un lock distribuido (E3).
CMD ["gunicorn", "--workers", "1", "--threads", "4", "--bind", "0.0.0.0:8080", "web_app:create_app()"]
