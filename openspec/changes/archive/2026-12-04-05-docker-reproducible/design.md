# Design

## Context

Rama `E1-fix/tech-debt-remediation`. Identity y Catalog arrancan con `alembic upgrade head && uvicorn`; Ticketing y Payments solo con `uvicorn`. Sus Dockerfiles ya copian el contrato desde `docs/api/`. Se respeta el ADR 001: cada servicio migra su esquema con su propio rol.

## Goals / Non-Goals

**Goals:** arranque desde cero sin pasos manuales; mismo comportamiento en macOS, Linux y Windows; E2E sin preparación.

**Non-Goals:** relay Catalog→Ticketing (E2), datos de demo (decisión abierta 1), varias réplicas por servicio, cambios en CI.

## Decisions

1. **Migrar en el `CMD` de la imagen** (`sh -c "alembic upgrade head && exec python -m uvicorn ..."`; `exec` para que `docker compose stop` llegue al proceso y no termine por SIGKILL). Alternativa: servicio `migrate` en Compose; descartada porque agrega contenedores y difiere de Identity y Catalog. Los `run --rm ... pytest` y la siembra reemplazan el `CMD`, así que no cambian.
2. **E2E:** `export COMPOSE_PROGRESS=plain`, `up -d --build --wait` y quitar el `alembic upgrade head` manual. Con la migración en el `CMD`, ese comando correría en paralelo con la del contenedor, y el `TRUNCATE` y la siembra podrían llegar antes que las tablas.
3. **Scripts mínimos:** `docker info`, `docker compose up -d --build --wait` y las URLs. Sin lógica propia, para que `.sh` y `.bat` no diverjan. El reseteo pide escribir `si` y ejecuta `down -v`.
6. **Roles en cada arranque:** servicio de un solo uso `db-roles` que ejecuta `02-service-roles.sql` (idempotente) antes de Ticketing y Payments, porque `init-db` solo corre al crear el volumen. Así sirve con los scripts y con `docker compose up`. Alternativa: hacerlo en los scripts; descartada porque `.sh` y `.bat` tendrían lógica propia.
7. **Alcance acotado a este proyecto:** `name: byteticket-tp2` en Compose (antes dependía del nombre de la carpeta), red propia del proyecto y scripts con `-p byteticket-tp2 -f docker-compose.yml`. Sin `prune` ni `--remove-orphans`. Consecuencia: los volúmenes anteriores quedan intactos pero sin usar, y quien tenga el stack anterior levantado debe bajarlo una vez (`docker compose -p <carpeta en minúsculas> down`).
4. **No crear `.env`** (decisión abierta 2).
5. **Finales de línea:** `.gitattributes` con `*.sh text eol=lf` y `*.bat text eol=crlf`.
8. **Runner unificado de pruebas (`test-runner` con `profiles: ["test"]`) y scripts `test.sh` / `test.bat`:** para ejecutar el 100% de la suite localmente sin engordar las imágenes de Gateway/Identity/Catalog ni instalar Python en el host, se agrega `docker/test-runner.Dockerfile` (dependencias de los 5 servicios backend + `ruff`, `import-linter`, `openapi-spec-validator`, `pytest`) y el servicio `test-runner` bajo `profiles: ["test"]` en `docker-compose.yml` conectado a `postgres`, `db-roles`, `redis` y `rabbitmq`. Los scripts `scripts/test.sh` y `scripts/test.bat` verifican `docker info`, levantan solo la infraestructura necesaria, ejecutan `docker compose -p byteticket-tp2 -f docker-compose.yml --profile test run --rm test-runner` y luego `docker compose -p byteticket-tp2 -f docker-compose.yml run --rm web pytest -q`. `scripts/e2e_checkout.sh` queda fuera del comando único porque vacía tablas de negocio (`TRUNCATE CASCADE`) y recrea contenedores en vivo.

## Flujo de arranque

```mermaid
sequenceDiagram
    participant U as Usuario
    participant S as setup
    participant C as Docker Compose
    participant T as Ticketing / Payments
    participant DB as PostgreSQL
    U->>S: ejecuta
    S->>C: docker info
    S->>C: up -d --build --wait
    C->>DB: arranca y espera healthy
    C->>T: arranca
    T->>DB: alembic upgrade head (rol del esquema)
    T-->>C: GET /health 200
    C-->>S: stack sano
    S-->>U: URLs
```

## Risks / Trade-offs

- `setup.bat` y `reset.bat` ya fueron validados en Windows; `test.bat` debe verificarse igualmente en Windows tras su implementación.
- El primer build de `test-runner` descarga dependencias de los 5 servicios backend (puede demorar unos minutos la primera vez, pero queda cacheado en capas de Docker).
- Con varias réplicas, dos migraciones podrían competir → fuera de alcance: hay una réplica (`container_name` fijo).
- El primer build necesita buena conexión → va en prerrequisitos; ningún script lo evita.
