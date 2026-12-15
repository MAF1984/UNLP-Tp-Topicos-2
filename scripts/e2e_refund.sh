#!/usr/bin/env bash
# Prueba de extremo a extremo de devoluciones (11-refunds-saga, ADR 008 rev. 2):
#   Cliente compra asiento -> solicita devolución -> Admin aprueba ->
#   Outbox -> RabbitMQ -> Payments -> RabbitMQ -> Ticketing -> asiento libre ->
#   otro cliente vuelve a comprar el mismo asiento.
# Todo en Docker. Uso: scripts/e2e_refund.sh
set -euo pipefail
cd "$(dirname "$0")/.."

export COMPOSE_PROGRESS=plain

docker compose up -d --build --wait postgres rabbitmq redis redis-cache identity catalog payments ticketing gateway >/dev/null

wait_healthy() {
  for _ in $(seq 1 60); do
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null)" = healthy ] && return 0
    sleep 1
  done
  echo "$1 no quedó healthy" >&2
  return 1
}

for service in ticketera-identity ticketera-catalog ticketera-payments ticketera-ticketing ticketera-gateway; do
  wait_healthy "$service"
done

docker compose run --rm --no-deps \
  -e BOOTSTRAP_ADMIN_EMAIL="${BOOTSTRAP_ADMIN_EMAIL:-admin@ticketera.local}" \
  -e BOOTSTRAP_ADMIN_PASSWORD="${BOOTSTRAP_ADMIN_PASSWORD:-AdminSecret123!}" \
  -v "$PWD/src/backend/e2e:/e2e" \
  ticketing python /e2e/refund_flow.py

echo "E2E de devoluciones completo: solicitud -> aprobación -> Saga COMPLETED -> asiento disponible y recomprado."
