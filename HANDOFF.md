# HANDOFF — change `03-ticketing-checkout`

Estado para retomar el trabajo sin contexto previo. **Actualizado hasta: change archivado (secciones 1 a 13 completas, 12.6 hecha).** Si leés esto después
de otra sección, mirá `git log` y `tasks.md`: la verdad está ahí; este archivo es el resumen.

## Dónde estamos

- Rama: `E1-feature/03-ticketing-checkout` (parte de `Development`). **Sin push y sin PR**: el PR a `Development` se abre
  recién al final, con código y tests pasando (decisión del equipo).
- Change de OpenSpec: `openspec/changes/03-ticketing-checkout/` (`proposal.md`, `design.md`, `tasks.md`, `specs/`).
  Validar siempre con `openspec validate 03-ticketing-checkout --strict`.
- Flujo: TDD estricto (test en rojo → código → verde), todo dentro de Docker, una sección por vez y **parar al terminarla
  para revisión**. `AGENTS.md` y `CLAUDE.md` están sin trackear a propósito: no tocarlos ni commitearlos.
- Commits: Conventional Commits en español, terminan con la línea `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

| Sección | Estado | Commit principal |
|---|---|---|
| 1 Andamiaje y arnés | hecha | `0c2371d` |
| 2 Tests en rojo (concurrencia, idempotencia) | hecha; **2.9 abierta hasta 10.10** | `7abe8e8` |
| 3 Dominio de Ticketing | hecha | `5f566b9` (+ `4b7928e` ajuste de spec) |
| 4 Puertos, fakes y casos de uso | hecha | `33d7c0f` (+ `4906c21` copia del precio) |
| 5 Adaptadores PostgreSQL, rutas de holds | hecha | `ea193ac` (+ `09cacd3`, `b914c92` ajustes) |
| 6 Idempotencia en PostgreSQL | hecha | `201235c` (+ `cbba03f` spec) |
| 7 Outbox, inbox y RabbitMQ | hecha | `e725489` |
| 8 Payments | hecha | `d24a4ce` (+ `d659d8e` reembolso en tres pasos, `5e205f7` backoff y un refund activo por pago) |
| 9 Circuit Breaker y cliente de Payments | hecha | `a9c21fc` |
| 10 Órdenes y saga en Ticketing | hecha | `81272e0` (+ `87775e6` HOLD_HAS_ORDER y reintento de deadlocks) |
| 11 Gateway y contratos | hecha | `7c7e473` |
| 12 Integración y cierre | hecha (12.6: ADR 009 a *Aceptado*; el 011 y el 010 ya lo estaban) | `9d675d2` y `411c586` |
| 13 Ajuste por ADR 010 rev. 3 y estructura de Development | hecha | merge `037bad1`, `c1d7f7d`, `4df26bd`, `053f6b2`, `d1006a4` |
| Merge de `02-catalog-events` (PR 6) | hecho | `17033ad` |
| Archivado | `openspec archive` hecho: `openspec/changes/archive/2026-11-23-03-ticketing-checkout/` | ver `git log` |

## Tests (todo vía Docker)

- Ticketing: `docker compose run --rm ticketing pytest` → **422 passed**. Payments: `docker compose run --rm payments pytest` → **129 passed**.
  Gateway e Identity (Development): `docker compose run --rm --no-deps -v "$PWD":/repo -w /repo gateway pytest src/backend/tests/gateway`.
- **Job "Run Tests" del CI reproducido** (con Catalog) en un contenedor limpio de Python 3.12 contra PostgreSQL real: 614 passed (todas las suites),
  `ruff`, `lint-imports` (11 contratos) y los 4 OpenAPI válidos. Las variables `CATALOG_*` del workflow son necesarias para la integración de Catalog. Cada servicio colecta solo su carpeta: `tests/ticketing`, `tests/payments`,
  `tests/gateway`, `tests/identity`, `tests/shared` (helpers: `FakeClock`, contratos de rutas y envelope, `jwt_factory`, `pg_harness`).
- Lint: `docker compose run --rm ticketing ruff check .` (config única en el `pyproject.toml` de la raíz).
- El código de los servicios está **dentro de la imagen** (solo `tests/` se monta): tras editar código, `docker compose build`.
  Para autocorregir lint en el host: `docker run --rm -v "$PWD":/r -w /r --entrypoint ruff <imagen> check src --fix`.
- E2E: `scripts/e2e_checkout.sh` (Identity real, 5 recorridos + seguridad). Criterios de los ADR: `pytest -m adr_criteria`.

## Pendientes y avisos para quien siga

- **El change está archivado** y `openspec/specs/` tiene las cuatro capabilities nuevas (`payments-gateway`, `ticketing-checkout-saga`,
  `ticketing-holds`, `ticketing-orders-idempotency`). **Falta el push y abrir el PR a `Development`** (decisión del equipo; no se hizo).
- `openspec validate --all --strict` marca `catalog-events` y `catalog-inventory` por el `Purpose` en `TBD` que dejó el archivado de
  `02-catalog-events`: no es de este change y no se tocó.
- Catalog ya está en Development y en la rama (PR 6), pero Ticketing todavía usa `catalog_seed_fake` (`scripts/seed_catalog.py`) en vez de
  consumir `catalog.event.published.v1`: integrarlo es trabajo de un change posterior.
- Identity: contrato confirmado (ES256, `kid`, `iss=ticketera-identity`, `aud=ticketera-api`, roles `client`/`event_owner`/`admin`).
- El formato de error de Ticketing (`{code, message, request_id}`) no se unifica con el del Gateway (`{"error": {...}}`) en este change.
- `IDENTITY_UNAVAILABLE` (503) es un código propio de Ticketing, aceptado.

## Mapa rápido

- `src/backend/ticketing/ticketing_app/` y `src/backend/payments/payments_app/`: `main.py` (fábrica `create_app`), `{domain,application,infrastructure}`. Fuera del paquete: `alembic/`, `openapi.yaml`, `README.md`.
- `src/backend/tests/{ticketing,payments,shared,gateway,identity,e2e}/` y `src/backend/e2e/` (scripts de E2E y p95).
- `docker/init-db/`: esquemas y roles por servicio. `docker-compose.yml`: servicios y variables.

## Identidad y Gateway (sección 13, reemplaza a la 11)
- Ticketing **ignora `X-User-*`** y valida el JWT ES256 de Identity (`JWKSVerifier`, copia propia, `create_app(token_verifier=...)`); solo el rol `client` compra. D2 y `src/backend/ticketing/README.md`.
- El Gateway es el de Development (`gateway_app`): Ticketing son 4 filas de `route_table.py` (`allowed_roles={"client"}`) y `TICKETING_SERVICE_URL` en `HttpxUpstreamProxy` (plazo 10 s). Reenvía `Authorization`. Se eliminaron `GATEWAY_AUTH_MODE`, el ruteo propio y los adaptadores de identidad por headers.
- `alembic/env.py` de Ticketing y Payments crea el esquema si falta (no lo intenta si existe: el rol del servicio no tiene CREATE sobre la base).
- Trampa de zsh: en comandos con tokens, escribir `${U}:ADMIN` y no `$U:ADMIN` (`:A` es un modificador).

## Sección 12 (cierre)
- E2E: `scripts/e2e_checkout.sh` (registro y login reales en Identity; 5 recorridos con el mock en cada modo + seguridad; vacía las tablas de negocio de Ticketing y Payments y re-siembra; al terminar restaura el mock en `success`). Driver en `src/backend/e2e/checkout_flow.py`.
- Criterios de los ADR 002 y 009: `pytest -m adr_criteria` (Ticketing 5, Payments 2). Redis detenido: 21 tests de concurrencia en verde (Ticketing no usa Redis).
- p95 (README de Ticketing), con JWT real: holds 93 ms, órdenes 150 ms. Script: `src/backend/e2e/perf_smoke.py`.
- Asserts de relleno quitados (`USER_A`, `original`, `ORDER_PAID`, `wait_for_next_clock`).
- **NO hecho a propósito (esperando confirmar el contrato con Identity):** tarea 12.6 (ADR 009 y 011 a *Aceptado*, ya no hay desvío del ADR 010 que anotar), `openspec archive` y verificar `openspec/specs/`. No se tocó ningún ADR.
- Trampa: el pytest de cada servicio lee su `pytest.ini` (no el `pyproject.toml` de la raíz); los markers se registran ahí.
