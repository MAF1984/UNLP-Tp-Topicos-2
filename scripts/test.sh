#!/usr/bin/env bash
# Corre linters, validación OpenAPI, suite completa del backend y suite del frontend en Docker.
# Uso: bash scripts/test.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if ! docker info >/dev/null 2>&1; then
  echo "Docker no está en funcionamiento. Abrí Docker Desktop, esperá a que diga 'running' y volvé a ejecutar." >&2
  exit 1
fi

echo "==> Levantando infraestructura de pruebas (postgres, redis, rabbitmq)..."
docker compose -p byteticket-tp2 -f docker-compose.yml up -d --wait postgres redis rabbitmq

echo "==> Ejecutando linters, contratos OpenAPI y suite completa del backend..."
docker compose -p byteticket-tp2 -f docker-compose.yml --profile test run --rm --build test-runner

echo "==> Ejecutando suite del frontend (ByteTicket)..."
docker compose -p byteticket-tp2 -f docker-compose.yml run --rm --no-deps --build web pytest -q

echo
echo "Todas las pruebas y validaciones pasaron correctamente."
