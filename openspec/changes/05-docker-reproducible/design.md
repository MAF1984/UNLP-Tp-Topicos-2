# Design

## Context

Rama `E1-fix/tech-debt-remediation`. Identity y Catalog arrancan con `alembic upgrade head && uvicorn`; Ticketing y Payments solo con `uvicorn`. Sus Dockerfiles ya copian el contrato desde `docs/api/`. Se respeta el ADR 001: cada servicio migra su esquema con su propio rol.

## Goals / Non-Goals

**Goals:** arranque desde cero sin pasos manuales; mismo comportamiento en macOS, Linux y Windows; E2E sin preparación.

**Non-Goals:** relay Catalog→Ticketing (E2), datos de demo (decisión abierta 1), varias réplicas por servicio, cambios en CI.

## Decisions

1. **Migrar en el `CMD` de la imagen** (`sh -c "alembic upgrade head && exec python -m uvicorn ..."`; `exec` para que `docker compose stop` llegue al proceso y no termine por SIGKILL). Alternativa: servicio `migrate` en Compose; descartada porque agrega contenedores y difiere de Identity y Catalog. Los `run --rm ... pytest` y la siembra reemplazan el `CMD`, así que no cambian.
2. **E2E:** `export COMPOSE_PROGRESS=plain`, `up -d --build --wait` y quitar el `alembic upgrade head` manual. Con la migración en el `CMD`, ese comando correría en paralelo con la del contenedor, y el `TRUNCATE` y la siembra podrían llegar antes que las tablas.
3. **Scripts mínimos:** `docker info`, `docker compose up -d --build --wait` y las URLs. Sin lógica propia, para que `.sh` y `.bat` no diverjan. El reseteo pide escribir `si` y ejecuta `docker compose down -v`.
4. **No crear `.env`** (decisión abierta 2).
5. **Finales de línea:** `.gitattributes` con `*.sh text eol=lf` y `*.bat text eol=crlf`.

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

- `setup.bat` y `reset.bat` no se pueden probar desde macOS → se documentan como **no probados** hasta que alguien los corra en Windows.
- Con varias réplicas, dos migraciones podrían competir → fuera de alcance: hay una réplica (`container_name` fijo).
- El primer build necesita buena conexión → va en prerrequisitos; ningún script lo evita.
