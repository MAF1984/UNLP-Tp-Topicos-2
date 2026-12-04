FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY src/backend/gateway/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY src/backend/gateway /app/src/backend/gateway

ENV PYTHONPATH="/app/src/backend/gateway"
ENV PORT=8000

EXPOSE 8000

CMD ["python", "-m", "uvicorn", "gateway_app.main:app", "--host", "0.0.0.0", "--port", "8000"]
