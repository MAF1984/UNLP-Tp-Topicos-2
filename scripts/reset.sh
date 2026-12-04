#!/usr/bin/env bash
# Borra los contenedores y TODOS los datos locales del proyecto. Uso: bash scripts/reset.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if ! docker info >/dev/null 2>&1; then
  echo "Docker no está en funcionamiento. Abrí Docker Desktop y volvé a ejecutar." >&2
  exit 1
fi

echo "Se van a borrar cuentas, eventos, órdenes, sesiones y colas."
read -r -p "Escribí 'si' para continuar: " respuesta || respuesta=""
if [ "$respuesta" != "si" ]; then
  echo "Cancelado: no se borró nada."
  exit 0
fi

docker compose -p byteticket-tp2 -f docker-compose.yml down -v
echo "Datos borrados. Para levantar de nuevo: bash scripts/setup.sh"
