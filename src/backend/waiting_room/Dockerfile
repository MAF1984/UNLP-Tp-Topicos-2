FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY src/backend/waiting_room/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY src/backend/waiting_room /app/src/backend/waiting_room

WORKDIR /app/src/backend/waiting_room
ENV PYTHONPATH="/app/src/backend/waiting_room"
ENV PORT=8004

EXPOSE 8004

CMD ["sh", "-c", "exec python -m uvicorn waiting_room_app.main:app --host 0.0.0.0 --port 8004"]
