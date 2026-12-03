#!/usr/bin/env bash
# Prueba de extremo a extremo (tarea 12.1): Gateway -> Ticketing -> Payments (mock) -> Outbox -> RabbitMQ -> Ticketing.
# Corre los recorridos success / reject / timeout / late_confirmation con el mock de Payments en cada modo.
# Cada recorrido registra un cliente real en Identity, hace login y compra con su JWT (Gateway y Ticketing lo validan).
# Todo en Docker. Uso: scripts/e2e_checkout.sh   (deja Payments con su configuración por defecto al terminar)
set -euo pipefail
cd "$(dirname "$0")/.."

# Con la salida redirigida, el progreso interactivo de Compose falla con "failed to get console"
export COMPOSE_PROGRESS=plain
export GATEWAY_TIMEOUT_S=1 UNKNOWN_RESOLVER_INTERVAL_S=3 MOCK_LATE_DELAY_S=2
cleanup() {  # vuelve a la configuración por defecto de Compose (mock en success, Gateway en none)
  unset MOCK_GATEWAY_BEHAVIOR MOCK_TIMEOUT_RESOLVES_TO GATEWAY_TIMEOUT_S UNKNOWN_RESOLVER_INTERVAL_S MOCK_LATE_DELAY_S
  docker compose up -d --force-recreate payments gateway >/dev/null 2>&1
}
trap cleanup EXIT

# Ticketing y Payments migran al arrancar: --wait garantiza que las tablas existan antes de vaciarlas y sembrar
docker compose up -d --build --wait postgres rabbitmq redis identity payments ticketing gateway >/dev/null

# Parte de cero: vacía las tablas de negocio de Ticketing y Payments (no las de versiones de Alembic) y vuelve a sembrar.
docker compose exec -T postgres psql -U "${POSTGRES_USER:-admin}" -d "${POSTGRES_DB:-ticketera_db}" -q >/dev/null <<'SQL'
DO $$ DECLARE t text; BEGIN
  FOR t IN SELECT format('%I.%I', schemaname, tablename) FROM pg_tables
           WHERE schemaname IN ('ticketing', 'payments') AND tablename NOT LIKE 'alembic_version%' LOOP
    EXECUTE 'TRUNCATE ' || t || ' CASCADE';
  END LOOP;
END $$;
SQL
docker compose run --rm ticketing python -m scripts.seed_catalog >/dev/null

wait_healthy() { for _ in $(seq 1 60); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null)" = healthy ] && return 0; sleep 1; done
  echo "$1 no quedó healthy" >&2; return 1; }

for service in ticketera-identity ticketera-ticketing ticketera-gateway; do wait_healthy "$service"; done

run() {  # run <escenario> <modo del mock> <resuelve el timeout a> <n_asiento>
  MOCK_GATEWAY_BEHAVIOR="$2" MOCK_TIMEOUT_RESOLVES_TO="$3" docker compose up -d --force-recreate payments >/dev/null
  wait_healthy ticketera-payments
  docker compose run --rm --no-deps -v "$PWD/src/backend/e2e:/e2e" ticketing python /e2e/checkout_flow.py "$1" "$4"
}

run success           success           succeeded 1
run reject            reject            succeeded 2
run timeout           timeout           succeeded 3
run late_confirmation late_confirmation succeeded 4
run timeout_failed    timeout           failed    2   # el asiento 2 quedó libre tras el rechazo
run seguridad         success           succeeded 0
echo "E2E completo: 5 recorridos y la verificación de seguridad en el estado esperado"
