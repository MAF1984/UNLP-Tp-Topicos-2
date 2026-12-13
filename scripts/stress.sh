#!/usr/bin/env bash
# Prueba de estrés de los RNF del ADR 012 (change 14-stress-test-rnf), todo en Docker y por el Gateway.
#
# Levanta el stack, prepara usuarios y eventos, corre los escenarios con k6 (perfil `stress` de Compose), verifica
# la integridad por SQL (0 dobles ventas, capacidad por zona, outbox sin publicar y lag de publicación) e imprime un
# resumen pasa/falla por escenario. Sale con 0 solo si todo pasa.
#
# Uso: scripts/stress.sh [--full] [--print-config] [--help] [escenario ...]
#
# Escenarios: apertura  apertura masiva con sala de espera (1.000 usuarios en la escala reducida)
#             lectura   lectura intensiva del catálogo con caché caliente, búsqueda y caché detenida
#             humo      comprobación mínima del lanzador y del Gateway (no se corre por defecto)
#             (contención, caos y resistencia: pendientes, tareas 4.2, 4.4 y 4.5 del change)
#
# Escala: por defecto la REDUCIDA (1.000 usuarios, 2 minutos); `--full` pide la COMPLETA del ADR 012 (10.000 usuarios,
# resistencia de 30 minutos), que necesita bastante memoria. Se puede afinar con variables de entorno:
#   STRESS_USERS          usuarios virtuales de la apertura          (reducida 1000, completa 10000)
#   STRESS_DURATION       duración de la carga sostenida de lectura  (reducida 2m, completa 5m)
#   STRESS_STORM_TIMEOUT  tope de la apertura                        (reducida 5m, completa 30m)
#   STRESS_RESISTANCE     duración de la resistencia                 (reducida 5m, completa 30m)
#   STRESS_CATALOG_SIZE   eventos publicados para la búsqueda        (2000)
#   STRESS_READ_RATE      lecturas de detalle por segundo en la lectura (reducida 200, completa 1000: ADR 012)
#   STRESS_SEARCH_RATE    búsquedas por segundo en la lectura         (reducida 40, completa 100)
#   WR_ADMIT_PER_SECOND / WR_MAX_ACTIVE   N y K de la sala de espera (10 y 100)
# `--print-config` muestra la configuración resuelta y sale, sin tocar Docker.
set -euo pipefail
cd "$(dirname "$0")/.."

AVAILABLE_SCENARIOS="apertura lectura humo"
DEFAULT_SCENARIOS="apertura lectura"

usage() {
  sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'
}

FULL=0
PRINT_CONFIG=0
SELECTED=""
for arg in "$@"; do
  case "$arg" in
    --full) FULL=1 ;;
    --print-config) PRINT_CONFIG=1 ;;
    -h|--help) usage; exit 0 ;;
    -*) echo "Opción desconocida: $arg" >&2; usage >&2; exit 2 ;;
    *)
      case " $AVAILABLE_SCENARIOS " in
        *" $arg "*) SELECTED="$SELECTED $arg" ;;
        *) echo "Escenario desconocido: $arg. Disponibles: $AVAILABLE_SCENARIOS" >&2; exit 2 ;;
      esac
      ;;
  esac
done
SELECTED="${SELECTED# }"
SELECTED="${SELECTED:-$DEFAULT_SCENARIOS}"

if [ "$FULL" = 1 ]; then
  PRESET=completo; D_USERS=10000; D_DURATION=5m; D_STORM=30m; D_RESISTANCE=30m; D_READ_RATE=1000; D_SEARCH_RATE=100
else
  PRESET=reducido; D_USERS=1000; D_DURATION=2m; D_STORM=5m; D_RESISTANCE=5m; D_READ_RATE=200; D_SEARCH_RATE=40
fi
STRESS_USERS="${STRESS_USERS:-$D_USERS}"
STRESS_DURATION="${STRESS_DURATION:-$D_DURATION}"
STRESS_STORM_TIMEOUT="${STRESS_STORM_TIMEOUT:-$D_STORM}"
STRESS_RESISTANCE="${STRESS_RESISTANCE:-$D_RESISTANCE}"
STRESS_CATALOG_SIZE="${STRESS_CATALOG_SIZE:-2000}"
STRESS_READ_RATE="${STRESS_READ_RATE:-$D_READ_RATE}"
STRESS_SEARCH_RATE="${STRESS_SEARCH_RATE:-$D_SEARCH_RATE}"
WR_ADMIT_PER_SECOND="${WR_ADMIT_PER_SECOND:-10}"
WR_MAX_ACTIVE="${WR_MAX_ACTIVE:-100}"

print_config() {
  echo "STRESS_PRESET=$PRESET"
  echo "STRESS_USERS=$STRESS_USERS"
  echo "STRESS_DURATION=$STRESS_DURATION"
  echo "STRESS_STORM_TIMEOUT=$STRESS_STORM_TIMEOUT"
  echo "STRESS_RESISTANCE=$STRESS_RESISTANCE"
  echo "STRESS_CATALOG_SIZE=$STRESS_CATALOG_SIZE"
  echo "STRESS_READ_RATE=$STRESS_READ_RATE"
  echo "STRESS_SEARCH_RATE=$STRESS_SEARCH_RATE"
  echo "WR_ADMIT_PER_SECOND=$WR_ADMIT_PER_SECOND"
  echo "WR_MAX_ACTIVE=$WR_MAX_ACTIVE"
  echo "STRESS_SCENARIOS=$SELECTED"
}
if [ "$PRINT_CONFIG" = 1 ]; then print_config; exit 0; fi

for scenario in $SELECTED; do
  [ -f "scripts/stress/$scenario.js" ] || { echo "El escenario '$scenario' todavía no está implementado (scripts/stress/$scenario.js)." >&2; exit 2; }
done

# ----------------------------------------------------------------------------------------------- ejecución
export COMPOSE_PROGRESS=plain
RESULTS=scripts/stress/results
PGUSER_="${POSTGRES_USER:-admin}"
PGDB_="${POSTGRES_DB:-ticketera_db}"
FAILED=0
SUMMARY=""
UNMET=""   # umbrales incumplidos (métrica, límite y valor medido), tomados de la salida de k6

trap 'docker compose start redis-cache >/dev/null 2>&1 || true' EXIT   # un escenario puede detenerla

psql_exec() { docker compose exec -T postgres psql -U "$PGUSER_" -d "$PGDB_" -v ON_ERROR_STOP=1 -At -F ' | ' "$@"; }
psql_checks() {  # integrity.sql por stdin; los parámetros viajan como GUC de la sesión (ver el encabezado del SQL)
  docker compose exec -T -e PGOPTIONS="-c stress.since=$SINCE -c stress.max_lag_s=${STRESS_MAX_LAG_S:-10}" \
    postgres psql -U "$PGUSER_" -d "$PGDB_" -v ON_ERROR_STOP=1 -At -F ' | ' -f -
}

k6() {
  docker compose --profile stress run --rm --no-deps -T \
    -e STRESS_USERS="$STRESS_USERS" -e STRESS_DURATION="$STRESS_DURATION" -e STRESS_STORM_TIMEOUT="$STRESS_STORM_TIMEOUT" \
    -e STRESS_RESISTANCE="$STRESS_RESISTANCE" -e STRESS_CATALOG_SIZE="$STRESS_CATALOG_SIZE" \
    -e STRESS_READ_RATE="$STRESS_READ_RATE" -e STRESS_SEARCH_RATE="$STRESS_SEARCH_RATE" \
    -e WR_ADMIT_PER_SECOND="$WR_ADMIT_PER_SECOND" -e WR_MAX_ACTIVE="$WR_MAX_ACTIVE" \
    -e STRESS_SMOKE_P95_MS="${STRESS_SMOKE_P95_MS:-1000}" -e PHASE="${PHASE:-}" \
    k6 "$@" 2> >(grep -v '^ Container' >&2)
}

record() {  # record <nombre> <código de salida>
  if [ "$2" = 0 ]; then SUMMARY="$SUMMARY
  pasa   $1"; else SUMMARY="$SUMMARY
  FALLA  $1 (código $2)"; FAILED=1; fi
}

run_k6_scenario() {  # run_k6_scenario <nombre> <script> [etiqueta]
  local code=0 label="${3:-$1}"
  k6 run --quiet --console-output "/results/$label.console.log" --summary-export "/results/$label.summary.json" \
    "/scripts/$2.js" 2>&1 | tee "$RESULTS/$label.out" || code=$?
  record "$label" "$code"
  if [ "$code" != 0 ]; then
    UNMET="$UNMET
  [$label]
$(grep -B1 '✗' "$RESULTS/$label.out" 2>/dev/null | grep -v '^--$' | sed 's/^ */    /' || true)"
  fi
}

echo "==> Escala: $(print_config | tr '\n' ' ')"
echo "==> Levantando el stack (con observabilidad)"
docker compose up -d --build --wait >/dev/null
mkdir -p "$RESULTS"
SINCE=$(psql_exec -c "SELECT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"')" </dev/null)

needs_state=0
for scenario in $SELECTED; do case "$scenario" in apertura|lectura) needs_state=1 ;; esac; done
if [ "$needs_state" = 1 ]; then
  echo "==> Preparación: usuarios y eventos publicados por el Gateway"
  rm -f "$RESULTS/state.json"
  if ! k6 run --quiet /scripts/prepare.js; then echo "FALLO: la preparación no terminó." >&2; exit 1; fi
  [ -s "$RESULTS/state.json" ] || { echo "FALLO: la preparación no dejó $RESULTS/state.json." >&2; exit 1; }
fi

for scenario in $SELECTED; do
  echo "==> Escenario: $scenario"
  case "$scenario" in
    apertura)
      run_k6_scenario apertura apertura
      code=0; python3 scripts/stress/fifo_check.py "$RESULTS/apertura.console.log" || code=$?
      record "apertura: orden FIFO de la admisión" "$code"
      ;;
    lectura)
      PHASE=warm run_k6_scenario lectura lectura lectura-cache-caliente
      docker compose stop redis-cache >/dev/null
      PHASE=bypass run_k6_scenario lectura lectura lectura-cache-detenida
      docker compose start redis-cache >/dev/null
      ;;
    humo) run_k6_scenario humo humo ;;
  esac
done

echo "==> Integridad por SQL (scripts/stress/integrity.sql, una consulta por esquema)"
cat scripts/stress/integrity.sql
deadline=$((SECONDS + ${STRESS_OUTBOX_WAIT_S:-60}))
while :; do
  violations=$(psql_checks < scripts/stress/integrity.sql || true)
  [ -z "$violations" ] && break
  # solo se reintenta mientras lo único que falla es el outbox pendiente (el relay todavía está publicando)
  if printf '%s\n' "$violations" | grep -qv '^outbox_pending' || [ "$SECONDS" -ge "$deadline" ]; then break; fi
  sleep 2
done
if [ -z "$violations" ]; then
  echo "Resultado: 0 violaciones (0 dobles ventas, capacidad por zona cerrada, outbox publicado, lag dentro del límite)"
  record "integridad SQL" 0
else
  echo "Resultado: VIOLACIONES"
  printf '%s\n' "$violations"
  record "integridad SQL" 1
fi

echo
echo "==> Resumen ($PRESET: $STRESS_USERS usuarios, carga sostenida de $STRESS_DURATION)$SUMMARY"
if [ -n "$UNMET" ]; then echo "    Umbrales incumplidos (métrica, límite y valor medido):$UNMET"; fi
echo "    Resultados detallados en $RESULTS/ y tablero en http://localhost:${GRAFANA_PORT:-3000} (ByteTicket — Stress test RNF)"
if [ "$FAILED" = 0 ]; then echo "OK: la prueba de estrés pasó."; else echo "FALLO: la prueba de estrés no pasó."; fi
exit "$FAILED"
