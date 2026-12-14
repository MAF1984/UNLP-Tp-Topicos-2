#!/usr/bin/env bash
# Levanta todo el stack, espera a que esté sano y carga 40 eventos de demo (idempotente).
# Uso: bash scripts/setup.sh [--no-seed]
set -euo pipefail
cd "$(dirname "$0")/.."

SEED_DEMO=true
for arg in "$@"; do
  case "$arg" in
    --no-seed) SEED_DEMO=false ;;
    *)
      echo "Opción no reconocida: $arg. Uso: bash scripts/setup.sh [--no-seed]" >&2
      exit 1
      ;;
  esac
done

if ! docker info >/dev/null 2>&1; then
  echo "Docker no está en funcionamiento. Abrí Docker Desktop, esperá a que diga 'running' y volvé a ejecutar." >&2
  exit 1
fi

if ! docker compose -p byteticket-tp2 -f docker-compose.yml up -d --build --wait; then
  echo "El stack no quedó sano. Revisá la conexión (el primer build descarga imágenes) y 'docker compose logs'." >&2
  exit 1
fi

if [ "$SEED_DEMO" = true ]; then
  echo
  echo "==> Cargando eventos de demo (idempotente, usar --no-seed para omitir)..."
  if ! docker compose -p byteticket-tp2 -f docker-compose.yml exec -T gateway python - < scripts/seed_demo_events.py; then
    echo "ADVERTENCIA: El stack quedó sano, pero falló la carga inicial de eventos de demo." >&2
  fi
fi

echo
echo "Listo."
echo "  Demo web:  http://localhost:${WEB_PORT:-8080}"
echo "  Gateway:   http://localhost:${GATEWAY_PORT:-8000}/health"
echo "  Dashboard: http://localhost:${GRAFANA_PORT:-3000}"
