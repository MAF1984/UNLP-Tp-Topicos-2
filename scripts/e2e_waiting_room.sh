#!/usr/bin/env bash
# Prueba de la sala de espera virtual de punta a punta (change 12, tareas 7.1 y 7.2), todo en Docker y por el Gateway:
#   1) apertura simulada con N usuarios virtuales (1.000 por defecto): tasa de admisión, tope de activos, orden FIFO,
#      403 sin token y latencia de un evento sin cola;
#   2) degradación: con redis-queue detenido, join 503 QUEUE_UNAVAILABLE, quien ya tiene token compra y el evento sin
#      cola sigue vendiendo; al volver redis-queue todo se recupera.
# Uso: scripts/e2e_waiting_room.sh [usuarios]      (deja redis-queue arriba al terminar)
set -euo pipefail
cd "$(dirname "$0")/.."
export COMPOSE_PROGRESS=plain
USERS="${1:-1000}"

trap 'docker compose start redis-queue >/dev/null 2>&1 || true' EXIT

docker compose up -d --build --wait postgres rabbitmq redis redis-queue redis-cache identity catalog payments ticketing waiting-room gateway >/dev/null

run() {  # ejecuta el recorrido dentro de la red de Compose (imagen de ticketing: solo biblioteca estándar)
  docker compose run --rm --no-deps -T -v "$PWD/src/backend/e2e:/e2e" \
    -e E2E_WR="${E2E_WR:-}" -e WR_ADMIT_PER_SECOND="${WR_ADMIT_PER_SECOND:-10}" -e WR_MAX_ACTIVE="${WR_MAX_ACTIVE:-100}" \
    ticketing python /e2e/waiting_room_smoke.py "$@" 2> >(grep -v '^ Container' >&2)
}

echo "==> Preparación: eventos con y sin cola publicados por el Gateway"
E2E_WR=$(run setup | tail -n 1)
python3 -c 'import json,sys; json.loads(sys.argv[1])' "$E2E_WR" 2>/dev/null || { echo "$E2E_WR"; exit 1; }
export E2E_WR

echo "==> Apertura simulada con $USERS usuarios"
run storm "$USERS"

echo "==> Degradación: redis-queue detenido"
prepared=$(run prepare | tail -n 1)
E2E_WR=$(python3 -c 'import json,sys; s=json.loads(sys.argv[1]); s["prepared"]=json.loads(sys.argv[2]); print(json.dumps(s))' "$E2E_WR" "$prepared")
export E2E_WR
docker compose stop redis-queue >/dev/null
run degraded

echo "==> Recuperación: redis-queue de vuelta"
docker compose start redis-queue >/dev/null
for _ in $(seq 1 30); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' ticketera-redis-queue 2>/dev/null)" = healthy ] && break; sleep 1
done
run recovered

echo "E2E waiting-room completo: apertura, degradación y recuperación en el estado esperado"
