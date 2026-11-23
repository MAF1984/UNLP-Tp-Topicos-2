FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY src/backend/identity/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY src/backend/identity /app/src/backend/identity

WORKDIR /app/src/backend/identity
ENV PYTHONPATH="/app/src/backend/identity"
ENV PORT=8001

EXPOSE 8001

CMD ["sh", "-c", "alembic upgrade head && python -m uvicorn identity_app.main:app --host 0.0.0.0 --port 8001"]
