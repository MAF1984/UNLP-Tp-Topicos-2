#!/usr/bin/env bash
# Carga 20 eventos ficticios variados en el ecosistema levantado (pasa por API Gateway -> Catalog -> RabbitMQ -> Ticketing & Recommendation).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "==> Cargando eventos de demo vía API Gateway (Docker-Only)..."
docker compose exec -T gateway python - < scripts/seed_demo_events.py
