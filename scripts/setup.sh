#!/usr/bin/env bash
# Levanta todo el stack y espera a que esté sano. Uso: bash scripts/setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if ! docker info >/dev/null 2>&1; then
  echo "Docker no está en funcionamiento. Abrí Docker Desktop, esperá a que diga 'running' y volvé a ejecutar." >&2
  exit 1
fi

if ! docker compose -p byteticket-tp2 -f docker-compose.yml up -d --build --wait; then
  echo "El stack no quedó sano. Revisá la conexión (el primer build descarga imágenes) y 'docker compose logs'." >&2
  exit 1
fi

echo
echo "Listo."
echo "  Demo web:  http://localhost:${WEB_PORT:-8080}"
echo "  Gateway:   http://localhost:${GATEWAY_PORT:-8000}/health"
echo "  Dashboard: http://localhost:${GRAFANA_PORT:-3000}"
