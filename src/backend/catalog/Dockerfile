FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY src/backend/catalog/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY src/backend/catalog /app/src/backend/catalog

WORKDIR /app/src/backend/catalog
ENV PYTHONPATH="/app/src/backend/catalog"
ENV PORT=8002

EXPOSE 8002

CMD ["sh", "-c", "alembic upgrade head && python -m uvicorn catalog_app.main:app --host 0.0.0.0 --port 8002"]
