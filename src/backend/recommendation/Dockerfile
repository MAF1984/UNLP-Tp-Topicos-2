FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY src/backend/recommendation/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY src/backend/recommendation /app/src/backend/recommendation

WORKDIR /app/src/backend/recommendation
ENV PYTHONPATH="/app/src/backend/recommendation"
ENV PORT=8003

EXPOSE 8003

CMD ["sh", "-c", "alembic upgrade head && exec python -m uvicorn recommendation_app.main:app --host 0.0.0.0 --port 8003"]
