# 🎟️ ByteTicket — Plataforma de Venta de Tickets para Eventos

![Python](https://img.shields.io/badge/Python-3.12-3776ab?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/Backend-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![Flask + HTMX](https://img.shields.io/badge/Demo_Web-Flask_3_+_HTMX-111827?style=flat-square&logo=flask&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/DB-PostgreSQL_16-336791?style=flat-square&logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Session/Cache-Redis_7-dc382d?style=flat-square&logo=redis&logoColor=white)
![RabbitMQ](https://img.shields.io/badge/Broker-RabbitMQ_3-ff6600?style=flat-square&logo=rabbitmq&logoColor=white)
![Coverage](https://img.shields.io/badge/Coverage_Backend-89.5%25-2ea44f?style=flat-square&logo=sonarcloud&logoColor=white)
![Methodology](https://img.shields.io/badge/Metodología-OpenSpec_SDD-6366f1?style=flat-square)

---

## 💡 ¿Qué es ByteTicket?

**ByteTicket** es una plataforma de venta de entradas para eventos, construida como un **sistema de microservicios** para el Trabajo Práctico de *Tópicos de Ingeniería de Software 2*. Permite a los organizadores publicar eventos con inventario **numerado** (asientos) o **por zonas**, y a los clientes reservar y comprar entradas **sin que un mismo ticket se venda dos veces**, incluso bajo concurrencia.

### Roles

| Rol | Qué puede hacer | Dónde se usa |
| :--- | :--- | :--- |
| `client` | Explorar el catálogo (búsqueda FTS y recomendaciones IA), pasar por sala de espera virtual si aplica, retener entradas (*hold* de 10 min), confirmar la orden con `Idempotency-Key`, consultar `Mis tickets` persistente y solicitar devoluciones | ByteTicket Web v2 y API |
| `event_owner` | Crear eventos, definir secciones numeradas o generales, activar sala de espera (`requires_queue`), publicar y cancelar eventos | ByteTicket Web v2 (panel del organizador) y API |
| `admin` | Gestionar usuarios (búsqueda por correo, filtro por rol, cambio de rol y habilitación/deshabilitación), aprobar/rechazar devoluciones y acceder a los endpoints administrativos | ByteTicket Web v2 (panel `/admin`) y API |

### Desafíos que resuelve la plataforma (Etapas I, II y III)

- **Doble venta:** *holds* con TTL de 10 min, locks transaccionales e `Idempotency-Key` (ADR 002).
- **Inventario numerado y no numerado:** asientos por fila y zonas con capacidad (ADR 011).
- **Consistencia distribuida en pagos y devoluciones:** Saga compensatoria con Outbox/Inbox sobre RabbitMQ, pasarela simulada (`success`, `reject`, `timeout`, `late_confirmation`) y flujo completo de devoluciones con aprobación administrativa y auditoría (ADR 008, ADR 009, ADR 014).
- **Seguridad y hardening:** JWT `ES256` con JWKS, rotación de *refresh tokens*, RBAC en API Gateway, CSRF y locks distribuidos en Redis para Web v2 (ADR 010, ADR 015).
- **Rendimiento, búsqueda e inteligencia:** caché Look-Aside en `redis-cache` con invalidación reactiva (ADR 004), búsqueda multicriterio PostgreSQL FTS + `pg_trgm` (ADR 006), recomendaciones RAG híbrido + LLM opcional (ADR 007) y sala de espera virtual FIFO en `redis-queue` (ADR 003).
- **Observabilidad y validación RNF:** logs JSON con `traceparent` / `X-Request-ID`, Prometheus + Grafana (`:3000`) y suite k6 de 5 escenarios de estrés (ADR 005, ADR 012, ADR 013).
- **Reproducibilidad:** todo el stack, las migraciones y las pruebas corren en Docker con un solo comando.

### Enlaces del proyecto

| Recurso | Enlace |
| :--- | :--- |
| **Repositorio** | <https://github.com/MAF1984/UNLP-Tp-Topicos-2> |
| **CI/CD (GitHub Actions)** | <https://github.com/MAF1984/UNLP-Tp-Topicos-2/actions> |
| **Pull Requests** | <https://github.com/MAF1984/UNLP-Tp-Topicos-2/pulls?q=is%3Apr> |
| **Calidad (SonarCloud)** | <https://sonarcloud.io/project/overview?id=MAF1984_UNLP-Tp-Topicos-2> |
| **Metodología (OpenSpec)** | <https://openspec.dev/> |

---

## 🎓 Información Académica

| Campo | Detalle |
| :--- | :--- |
| **Institución / Carrera** | Maestría y Especialización en Ingeniería de Software — **UNLP** |
| **Curso de Postgrado** | *Tópicos de Ingeniería de Software 2* |
| **Docentes** | Dr. Luis Mariano Bibbó (UNLP) · Dr. Andrés Díaz Pace (ISISTAN) · Dr. Joaquín Bogado (UNLP) |
| **Integrantes** | Mariano Fleming · Julián Gelvez |
| **Etapa Actual** | **Etapas I, II y III completadas** · 7 microservicios backend + ByteTicket Web v2 · 17 changes archivados, 37 specs vigentes y 15 ADRs |

### 👥 Equipo, Entorno y Herramientas de IA

La heterogeneidad de sistemas operativos del equipo (**Windows + macOS**) motivó el enfoque **Docker-Only**, las reglas de finales de línea en `.gitattributes` y los scripts multiplataforma (`.sh` y `.bat`):

| Integrante | Sistema operativo | Scripts y terminal |
| :--- | :--- | :--- |
| **Mariano Fleming** | **Windows** (Docker Desktop) | `scripts\*.bat` · PowerShell / Git Bash |
| **Julián Gelvez** | **macOS** | `scripts/*.sh` · Bash / Zsh |

**Modelos de IA utilizados:**

| Uso | Herramientas | Modelos |
| :--- | :--- | :--- |
| **Desarrollo asistido** (Mariano y Julián) | Google Antigravity · Claude Code · OpenSpec CLI (skills en `.agents/` y `.claude/`) | Gemini 4 Neon · Gemini 4 Carbon · Claude Sonnet 5.5 · Claude Opus 5.5 |
| **Revisión automática de PRs** (CI) | GitHub Actions · `scripts/ci/gemini_pr_review.py` · Gemini API | `gemini-2.5-flash` (principal) · `gemini-2.0-flash` y `gemini-flash-lite-latest` (*fallback*) |

---

## 📑 Índice Rápido

- [¿Qué es ByteTicket?](#-qué-es-byteticket)
- [Equipo, Entorno y Herramientas de IA](#-equipo-entorno-y-herramientas-de-ia)
- [Inicio Rápido y Pruebas (Docker-Only)](#-inicio-rápido-y-pruebas-docker-only)
- [Arquitectura del Sistema](#-arquitectura-del-sistema)
- [Observabilidad y Dashboards](#-observabilidad-y-dashboards-adr-005--adr-013)
- [Entregables y Trazabilidad con lo Pedido](#-entregables-y-trazabilidad-con-lo-pedido)
- [Flujo de Trabajo con OpenSpec (SDD)](#-flujo-de-trabajo-con-openspec-spec-driven-development)
- [Flujo de GitHub y Automatización (GitHub Actions)](#-flujo-de-github-y-automatización-github-actions)
- [Políticas de Branches, PRs y Commits](#-políticas-de-branches-prs-y-commits)
- [Bitácora y Relevamiento de Calidad / Deuda Técnica](#-bitácora-y-relevamiento-de-calidad--deuda-técnica)
- [Estructura del Repositorio e Índice Documental](#-estructura-del-repositorio-e-índice-documental)
- [Roadmap del Proyecto](#-roadmap-del-proyecto)
- [Licencia](#-licencia)

---

## 🚀 Inicio Rápido y Pruebas (Docker-Only)

**Prerrequisitos:** Docker Desktop (o Docker Engine con Compose v2) abierto y en estado *running*; puertos `8080`, `8000`, `3000`, `5432`, `6379`, `5672` y `15672` libres; conexión a internet en el primer build. No hace falta instalar Python ni crear un archivo `.env`.

### 1. Levantar todo el ecosistema

**macOS y Linux**
```bash
scripts/setup.sh
```

**Windows**
```bat
scripts\setup.bat
```

El script espera a que todos los servicios estén `healthy` y aplica automáticamente las migraciones y roles de base.
- **Demo Web ByteTicket:** <http://localhost:8080>
- **API Gateway (Healthcheck):** <http://localhost:8000/health>
- **Dashboard de Observabilidad (Grafana):** <http://localhost:3000> *(acceso anónimo `Viewer` sin login manual)*
- **RabbitMQ Management UI:** <http://localhost:15672>

> Para borrar volúmenes y empezar de cero (pide confirmación y solo afecta al proyecto `byteticket-tp2`): `bash scripts/reset.sh` / `scripts\reset.bat`. Para apagar sin borrar datos: `docker compose down`. Guion paso a paso de la demo en [`src/frontend/README.md`](./src/frontend/README.md).
>
> **Eventos ficticios de demo (40 eventos, idempotente):** `scripts/setup.sh` y `scripts\setup.bat` cargan automáticamente **40 eventos variados** (incluyendo 3 eventos masivos con sala de espera virtual `requires_queue = true`) vía API Gateway (`scripts/seed_demo_events.py`), disparando automáticamente los eventos RabbitMQ hacia Ticketing, Waiting Room y Recommendation. Si querés levantar el stack con la base vacía, pasá `--no-seed` (`bash scripts/setup.sh --no-seed` o `scripts\setup.bat --no-seed`).

> **API Key de Gemini (opcional para recomendaciones con LLM):** el ecosistema funciona **100% sin credenciales** (`scripts/setup` y `scripts/test` no requieren `.env`). Sin `GEMINI_API_KEY`, el servicio `recommendation` usa embeddings locales determinísticos y degradación automática a top-k. Para activar el LLM real (`gemini-2.5-flash`) con explicaciones personalizadas en local, copiar `.env.example` a `.env` (ignorado por Git), definir `GEMINI_API_KEY=<tu_key>` y reiniciar `docker compose up -d recommendation`. Nunca subir API keys al repositorio.

### 2. Correr toda la suite de tests y validaciones en Docker

Un único comando ejecuta localmente —sin instalar Python en el host— `ruff`, `lint-imports` (16 contratos hexagonales), la validación de los **6 contratos OpenAPI**, toda la suite del backend (Gateway, Identity, Catalog, Ticketing, Payments, Recommendation, Waiting Room y E2E Python) y la suite del frontend:

**macOS y Linux**
```bash
bash scripts/test.sh
```

**Windows**
```bat
scripts\test.bat
```

### 3. Prueba E2E en vivo, colecciones Bruno y Stress Test (k6)

```bash
# Flujo E2E en vivo contra el stack real (vacía las tablas de negocio de Ticketing y Payments).
# No siembra inventario: crea un owner, un evento y sus secciones, lo publica por el Gateway y espera a que
# Catalog -> RabbitMQ -> Ticketing lo proyecten (GET /events/{id}/availability) antes de comprar.

# macOS, Linux o WSL
bash scripts/e2e_checkout.sh

# Git Bash en Windows
MSYS_NO_PATHCONV=1 bash scripts/e2e_checkout.sh

# Flujo E2E de devoluciones (ADR 008 rev. 2): compra -> solicitud -> aprobación admin -> Saga COMPLETED -> recompra del asiento
bash scripts/e2e_refund.sh

# Suite de pruebas de estrés y validación de RNFs (ADR 012, k6 en perfil stress + integridad SQL)
bash scripts/stress.sh            # escala reducida por defecto (los 5 escenarios)
scripts\stress.bat                # Windows (usa Git Bash)
bash scripts/stress.sh --full     # escala completa (10.000 VUs apertura, 30m resistencia)
```

También hay colecciones HTTP ejecutables en [`bruno/`](./bruno/) (`01-auth-gateway`, `02-catalog-events` y `03-refunds`).

#### 📈 Resumen de Pruebas de Estrés (ADR 012 — Validado)

![Resumen de los 5 escenarios de estrés e integridad SQL](./docs/stress-test/assets/stress-scenarios-summary.svg)

La suite `scripts/stress.sh` valida los 5 escenarios del [ADR 012](./docs/adr/012-Requisitos%20no%20funcionales%20cuantificados.md) (monitoreables en Grafana en el tablero **ByteTicket — Stress test RNF**):
- **Apertura masiva:** `1.000` VUs en cola FIFO (`0` inversiones), `100 %` `403 ADMISSION_REQUIRED` sin token, `5xx < 1 %`.
- **Contención extrema:** `100` VUs sobre 1 asiento → exacto `1×201` + `99×409 SEAT_UNAVAILABLE`; `200` VUs sobre zona de 50 → exacto `50×201` + `150×409 ZONE_SOLD_OUT`; **`0` dobles ventas** verificadas por `scripts/stress/integrity.sql`.
- **Lectura intensiva (2.000 eventos):** con caché caliente `p95 < 200 ms` (`23.8 ms` en Prometheus, hit ratio `≥ 90 %`) y búsqueda `p95 < 500 ms`; **sin caché (`redis-cache` detenido), el `p95` sube a ~3 s** (con `200 X-Cache: BYPASS` sin 5xx), evidenciando el impacto del ADR 004.
- **Caos controlado:** caídas y recuperación sin reinicios de `redis-cache`, `payments` (`503 PAYMENTS_UNAVAILABLE` + `Retry-After` sin consumir `Idempotency-Key`) y `rabbitmq` (`0` eventos perdidos en outbox).
- **Resistencia sostenida (5 min):** `6.002/6.002` checks OK, `POST /holds` **`p95 = 13.5 ms`** (`p99 = 20.2 ms`) y **`0.00 %` 5xx** en todas las ventanas de 5 min.

👉 **Informe completo con gráficos y consultas Prometheus:** [`docs/stress-test/README.md`](./docs/stress-test/README.md)

**Eventos de Catalog hacia Ticketing (operación).** Al publicar un evento, Catalog lo registra en `catalog.outbox` y su relay lo
envía a RabbitMQ; Ticketing lo proyecta y queda vendible en segundos (contrato en el [ADR 014](./docs/adr/014-Contrato%20de%20eventos%20de%20Catalog%20y%20su%20consumo.md)).

| Variable | Servicio | Por defecto | Efecto |
| :--- | :--- | :--- | :--- |
| `CATALOG_BACKGROUND_ENABLED` | `catalog` | `true` en Compose (ausente = `false`) | Activa el relay del outbox; sin ella Catalog no abre conexión con RabbitMQ y los eventos quedan en el outbox |
| `RABBITMQ_HOST` / `_PORT` / `_USER` / `_PASSWORD` | `catalog` | `rabbitmq` / `5672` / `guest` / `guest` | Conexión al broker (se reintenta cada 5 s si no está disponible) |
| `EVENTS_EXCHANGE` | `catalog`, `ticketing`, `payments` | `ticketera.events` | Exchange `topic` compartido |
| `OUTBOX_RELAY_INTERVAL_S` | `catalog`, `ticketing`, `payments` | `1` | Cadencia del relay |

- **RabbitMQ caído:** publicar, cancelar o editar un evento sigue respondiendo 200 y `/health` de Catalog no cambia; las filas quedan
  pendientes y se publican en orden al volver el broker.
- **Mensaje no ruteable:** Catalog publica con `mandatory=True`. Si ninguna cola está enlazada a la routing key (por ejemplo, Ticketing
  todavía no declaró `ticketing.catalog-events`), la fila **no** se marca como publicada: suma `attempts`, guarda
  `last_error = 'UNROUTABLE: <routing key>'` y se reintenta cada segundo con un `WARNING`; los eventos siguientes esperan para conservar el
  orden. Se resuelve solo al declararse la cola. Para inspeccionarlo:
  `docker compose exec postgres psql -U admin -d ticketera_db -c "SELECT seq, event_type, attempts, last_error FROM catalog.outbox WHERE published_at IS NULL ORDER BY seq"`.
- Un mensaje inválido para Ticketing se reintenta 5 veces y termina en `ticketing.catalog-events.dlq` (consola de RabbitMQ en `:15672`).

**Caché de lectura (Etapa II, ADR 004).** Catalog y Ticketing cachean sus lecturas públicas en una instancia Redis dedicada, `redis-cache`
(`allkeys-lru`, memoria acotada, sin persistencia), y la invalidan con los eventos de Catalog. Ningún dato cacheado es fuente de verdad.

| Variable | Servicio | Por defecto | Efecto |
| :--- | :--- | :--- | :--- |
| `CACHE_ENABLED` | `catalog`, `ticketing` | `true` en Compose | Con `false` no se abre conexión con la caché y todas las lecturas salen de PostgreSQL |
| `CACHE_REDIS_URL` | `catalog`, `ticketing` | `redis://redis-cache:6379/0` | Instancia de caché |
| `CACHE_SEARCH_TTL_S` | `catalog` | `30` | TTL base (segundos) de los resultados de `GET /events/search` |
| `CACHE_MAXMEMORY` | `redis-cache` | `128mb` | Memoria máxima antes de expulsar entradas (LRU) |

- **Ver si una respuesta salió de la caché:** la cabecera `X-Cache` vale `HIT`, `MISS`, `STALE` o `BYPASS`; por ejemplo,
  `curl -si http://localhost:8000/events | grep -i x-cache` (la primera vez `MISS`, después `HIT`). El detalle de un evento, el
  listado y la grilla de asientos de una sección publicada se sirven desde la caché; borradores, `GET /events/mine` y errores no.
- **Métricas:** `cache_requests_total`, `cache_invalidations_total` y `cache_breaker_state` en `GET /metrics` de cada servicio.
- **Vaciar la caché** (solo afecta a la caché, no a sesiones ni a datos): `docker compose exec redis-cache redis-cli FLUSHALL`.
- **Inspeccionarla:** `docker compose exec redis-cache redis-cli --scan --pattern 'catalog:*'`.
- **Redis caído:** las lecturas responden desde PostgreSQL, sin errores 5xx.

**Sala de espera virtual (Etapa III, ADR 003 rev. 3).** Un evento con `requires_queue = true` obliga a pasar por una cola FIFO antes de
comprar: el cliente entra con `POST /waiting-room/events/{id}/join`, consulta `GET .../position` (cada consulta es su *heartbeat*; sin señal
durante 60 s pierde el lugar) y, al ser admitido, recibe un `admission_token` (ES256, 10 min, ligado a su usuario y al evento) que debe enviar
en `X-Admission-Token` a `POST /holds`; sin él, 403 `ADMISSION_REQUIRED`. Los eventos sin cola no cambian.

| Variable | Servicio | Por defecto | Efecto |
| :--- | :--- | :--- | :--- |
| `WR_ADMIT_PER_SECOND` | `waiting-room` | `10` | N: admisiones por segundo y por evento |
| `WR_MAX_ACTIVE` | `waiting-room` | `100` | K: compradores activos a la vez por evento (se libera al pagar, fallar la orden o vencer el token) |
| `WR_TOKEN_TTL_S` / `WR_PRESENCE_TIMEOUT_S` | `waiting-room` | `600` / `60` | Vida del token y tiempo sin consultar antes de perder la posición |
| `WR_SIGNING_KEY_PEM` / `WR_SIGNING_KEY_ID` | `waiting-room` | vacío / `wr-key-1` | Clave ES256 de firma; con `WR_ALLOW_EPHEMERAL_KEY=true` (solo desarrollo) se genera una por arranque |
| `WR_JWKS_URL` | `ticketing` | `http://waiting-room:8004/.well-known/jwks.json` | De dónde toma las claves para validar el token, sin llamar al Waiting Room por solicitud |
| `QUEUE_MAXMEMORY` | `redis-queue` | `256mb` | Memoria de la cola (`noeviction`: una posición nunca se expulsa) |

- **Activar la cola de un evento:** `PATCH /events/{id}` con `{"requires_queue": true}` (owner o admin); viaja en `catalog.event.updated.v1`.
- **Ver la cola:** `docker compose exec redis-queue redis-cli --scan --pattern 'wr:*'` y `ZCARD 'wr:{<event_id>}:queue'`; métricas
  `waiting_room_queue_length`, `waiting_room_active` y `waiting_room_admitted_total` en `GET /metrics` del servicio.
- **`redis-queue` caído:** `join` y `position` responden 503 `QUEUE_UNAVAILABLE` (*fail closed*) solo en eventos con cola; quien ya tiene token
  sigue comprando y los demás eventos no se ven afectados. Al volver, el servicio se recupera solo.
- **Verificarla:** `bash scripts/e2e_waiting_room.sh [usuarios]` (1.000 por defecto) corre la apertura simulada y la degradación.
- **Alcance:** *polling* en lugar de SSE, sin CAPTCHA, sin límite por IP, sin orden aleatorio previo y con N y K fijos; el ADR 003 rev. 3 explica el motivo de cada recorte.

**Búsqueda multicriterio (Etapa III, ADR 006 rev. 3).** `GET /events/search` es público y vive en Catalog: PostgreSQL Full-Text Search
(`tsvector` con pesos, configuración `spanish` sin acentos) más `pg_trgm` para tolerar errores de tipeo. El índice se actualiza en la misma
transacción que el evento (sin lag) y solo devuelve eventos `PUBLISHED` vigentes. Parámetros: `q` (hasta 100 caracteres), `category`, `city`,
`from`, `to`, `min_price_cents`, `max_price_cents`, `organizer`, `participant`, `sort=relevance|date`, `page`, `page_size`.

- **Probarla** (después de `docker compose up -d --build catalog gateway`, que aplica la migración `0003`):
  `curl -s "http://localhost:8000/events/search?q=festival&city=La%20Plata&sort=relevance"`; con un typo (`q=Festival%20de%20Jaz`) encuentra igual.
- **Ver la caché:** `curl -si "http://localhost:8000/events/search?q=festival" | grep -i x-cache` (la primera vez `MISS`, después `HIT`).
  Los resultados se cachean 30 s con la versión de namespace de los listados: `published`, `updated` y `cancelled` los invalidan; `capacity_changed` no.
- **Sin caché** (`CACHE_ENABLED=false` o Redis caído) responde igual desde PostgreSQL, con `X-Cache: BYPASS`.
- Las extensiones `pg_trgm` y `unaccent` se instalan en el schema `catalog` (el rol `catalog_svc` no accede a `public`); el `downgrade` de la
  migración no las desinstala.

Para explorar y probar las APIs de forma interactiva también se incluyen colecciones ejecutables en [`bruno/01-auth-gateway/`](./bruno/01-auth-gateway/) y [`bruno/02-catalog-events/`](./bruno/02-catalog-events/).

---

## 🧱 Arquitectura del Sistema

**ByteTicket** implementa una **Arquitectura de Microservicios con Arquitectura Hexagonal (Puertos y Adaptadores)** estricta —verificada automáticamente mediante contratos en `import-linter`— y aislamiento de persistencia **Database-per-Service** con esquemas y roles independientes en PostgreSQL (`identity`, `catalog`, `ticketing`, `payments`, `reco`).

![Arquitectura de Microservicios de ByteTicket](./docs/assets/architecture-byteticket.svg)

### Servicios, Puertos y Documentación Individual

Cada microservicio cuenta con su propia guía técnica detallada (arquitectura hexagonal, diagramas Mermaid de flujo/datos, endpoints, eventos RabbitMQ, integraciones y comandos Docker):

| Servicio | Tecnología | Puerto Host | Guía Técnica | Responsabilidad |
| :--- | :--- | :---: | :--- | :--- |
| `web` (ByteTicket) | Flask 3 · Jinja2 · HTMX | `8080` | [`src/frontend/README.md`](./src/frontend/README.md) | BFF y portal Web v2 para Cliente, Organizador y Admin (CSRF, cookie `HttpOnly` en Redis) |
| `gateway` | FastAPI | `8000` | [`docs/api/gateway.md`](./docs/api/gateway.md) | Punto único de entrada, validación JWT ES256/JWKS, RBAC, pool persistente, bitácora HTTP y métricas (`:9100`) |
| `identity` | FastAPI · SQLAlchemy 2 | interno (`8001`) | [`docs/api/identity.md`](./docs/api/identity.md) | Registro, login Argon2id, tokens ES256/JWKS, rotación de refresh tokens y administración de usuarios (`GET /admin/users`) |
| `catalog` | FastAPI · SQLAlchemy 2 | interno (`8002`) | [`docs/api/catalog.md`](./docs/api/catalog.md) | Ciclo de vida de eventos (`DRAFT → PUBLISHED → CANCELLED`), inventario base, FTS + `pg_trgm`, caché Look-Aside y relay Outbox |
| `ticketing` | FastAPI · SQLAlchemy 2 | interno (`8000`) | [`docs/api/ticketing.md`](./docs/api/ticketing.md) | Holds (10 min), prevención de doble venta, órdenes idempotentes, control de admisión JWKS, disponibilidad cacheada y Saga de devoluciones |
| `waiting-room` / `redis-queue` | FastAPI · Redis 7 (AOF, `noeviction`) | interno (`8004`) | [`docs/api/waiting-room.md`](./docs/api/waiting-room.md) | Sala de espera virtual FIFO con scripts Lua atómicos, dosificación (`N`/`K`) y emisión de tokens de admisión `ES256` |
| `payments` | FastAPI · SQLAlchemy 2 | interno (`8000`) | [`docs/api/payments.md`](./docs/api/payments.md) | Pasarela de pagos mock configurable, webhooks HMAC-SHA256, resolución de `UNKNOWN` y reembolsos resilientes en 3 pasos |
| `recommendation` | FastAPI · SQLAlchemy 2 | interno (`8003`) | [`docs/api/recommendation.md`](./docs/api/recommendation.md) | Recomendaciones semánticas RAG vectorial + perfil 30d + LLM Gemini opcional, guardrail anti-alucinación y Circuit Breaker |
| `db-roles` | PostgreSQL 16 (one-shot) | — | `docker/init-db/` | Aplica de forma idempotente los roles aislados por esquema en cada arranque |
| `test-runner` | Python 3.12 (`profile: test`) | — | `docker/test-runner.Dockerfile` | Runner efímero bajo demanda que espeja el CI (`ruff`, `lint-imports`, OpenAPI y `pytest`) |
| `postgres` / `redis` / `redis-cache` / `rabbitmq` | Postgres 16 · Redis 7 (×2) · RabbitMQ 3 | `5432` / `6379` / interno / `5672` (`15672` UI) | `docker-compose.yml` | Persistencia por esquemas, sesiones BFF (`redis`), caché Look-Aside `allkeys-lru` (`redis-cache`) y mensajería de eventos/saga |
| `grafana` / `loki` / `alloy` / `prometheus` | Grafana 11.4 · Loki 3.3 · Alloy 1.5 · Prometheus 3.0 | `3000` (Grafana) | `docker/observability/` | Stack de observabilidad (ADR 013): métricas HTTP p50/p95/p99, tokens LLM, cola virtual y correlación de logs por `trace_id` |

### Stack Tecnológico y Versiones

| Capa | Tecnología y versión |
| :--- | :--- |
| **Lenguaje** | Python `3.12` (imagen `python:3.12-slim`; `requires-python >=3.12`) |
| **API REST** | FastAPI `>=0.115` · Uvicorn `>=0.32` · Pydantic `>=2.9` · httpx `>=0.27` |
| **Persistencia** | SQLAlchemy `>=2.0.35` (asyncio) · SQLModel `>=0.0.22` (Identity y Catalog) · Alembic `>=1.13` · asyncpg `>=0.29` |
| **Seguridad** | PyJWT `>=2.9` (`ES256`) · argon2-cffi `>=23.1` (hash de contraseñas en Identity) |
| **Mensajería** | aio-pika `>=9.4` · RabbitMQ `3-management-alpine` |
| **Datos e infraestructura** | PostgreSQL `16-alpine` · Redis `7-alpine` (cliente redis-py `>=5.1` en Gateway y `8.2.0` en la web) · Docker Compose v2 |
| **Demo web** | Flask `3.1.3` · Flask-Session `0.8.0` · Gunicorn `27.0.1` · httpx `0.28.1` · HTMX `2.0.11` y Pico.css `2.1.1` (CDN con SRI) |
| **Observabilidad** | Grafana `11.4.0` · Loki `3.3.2` · Grafana Alloy `v1.5.1` · Prometheus `v3.0.1` · `prometheus-client` · W3C `traceparent` + `X-Request-ID` |
| **Calidad y pruebas** | pytest (`>=8.3` backend · `9.2.0` web) · pytest-asyncio `>=0.24` · pytest-cov `>=5.0` · fakeredis `2.41.0` · Ruff `>=0.7` · import-linter · openapi-spec-validator `>=0.7.1` |
| **Metodología y CI** | OpenSpec CLI `2.1.1` · GitHub Actions (`checkout@v4`, `setup-python@v5`, `upload/download-artifact@v4`) · SonarCloud · Gemini API |

> **Nota:** el backend declara versiones mínimas en cada `requirements.txt`; la demo web fija versiones exactas con hashes en `src/frontend/requirements.lock`, que es lo que instala el CI.

---

## 🔭 Observabilidad y Dashboards (ADR 005 & ADR 013)

Todos los servicios (`web`, `gateway`, `identity`, `catalog`, `ticketing`, `payments`, `recommendation` y `waiting-room`) están instrumentados de forma uniforme sin acoplamiento entre sí:

![Arquitectura de Observabilidad de ByteTicket](./docs/assets/observability-architecture.svg)

- **Correlación distribuida:** cada solicitud genera o propaga cabeceras W3C `traceparent` y `X-Request-ID` de punta a punta, permitiendo reconstruir una operación completa (Web → Gateway → Microservicios) en un solo filtro.
- **Logs estructurados JSON (`Alloy → Loki`):** emitidos por `stdout` sin PII ni credenciales, incluyendo `service`, `trace_id`, `request_id`, `duration_ms`, `auth_ms` (Gateway) y `llm_ms` / `llm_tokens` (Recommendation).
- **Métricas Prometheus (`GET /metrics`):** cada servicio usa un `CollectorRegistry` aislado; el Gateway expone sus métricas solo en el puerto interno `:9100` (en `:8000/metrics` público responde `404`).
- **Dashboards listos en <http://localhost:3000>** *(acceso anónimo `Viewer`, provisionados como código en [`docker/observability/`](./docker/observability/)):*
  1. **ByteTicket — HTTP Metrics Overview:** RPS, latencias `p50`/`p95`/`p99`, tiempo de verificación JWT (`auth_ms`) y tasa de errores `4xx`/`409`/`5xx`.
  2. **ByteTicket — Trace & Log Explorer:** búsqueda interactiva de logs JSON por `service`, `outcome`, `trace_id` y `request_id`.

---

## 📦 Entregables y Trazabilidad con lo Pedido

### Requisitos de la entrega

| # | Requisito | Estado | Evidencia |
| :-: | :--- | :-: | :--- |
| 1 | `CONTRIBUTE.md` con flujo de trabajo (feature branch, tests, CI) | ✅ | [`CONTRIBUTE.md`](./CONTRIBUTE.md) · [`.github/workflows/pr-pipeline.yml`](./.github/workflows/pr-pipeline.yml) |
| 2 | Changes archivados con specs, design y tasks | ✅ | 17 changes en [`openspec/changes/archive/`](./openspec/changes/archive/), cada uno con `proposal.md`, `specs/`, `design.md` y `tasks.md` |
| 3 | Mockups, APIs funcionales y tests de unidad | ✅ | Mockups: [`docs/mockups/`](./docs/mockups/E1-byteticket-mockups.md) · APIs: [`docs/api/`](./docs/api/README.md), [`bruno/`](./bruno/) y `scripts/e2e_checkout.sh` · Demo: [`src/frontend/`](./src/frontend/) · Tests: `src/backend/tests/` y `src/frontend/tests/` (se corren con `scripts/test.sh` o `scripts\test.bat`) |
| 4 | Bitácora de documentación | ✅ | [`docs/bitacora.md`](./docs/bitacora.md) |

### Entregables en detalle

| Entregable | Ubicación en el Repositorio | Descripción |
| :--- | :--- | :--- |
| **Flujo de trabajo y CI** | [`CONTRIBUTE.md`](./CONTRIBUTE.md) | Metodología SDD, ramas protegidas, sistema de carriles (*Lanes*), Conventional Commits, política de IA y pipeline CI/CD. |
| **Bitácora de documentación** | [`docs/bitacora.md`](./docs/bitacora.md) | Registro cronológico completo de decisiones, setup, trazabilidad de ADRs, rondas de desarrollo e hitos de la Etapa I. |
| **Changes archivados (OpenSpec)** | [`openspec/changes/archive/`](./openspec/changes/archive/) | Los 17 *changes* cerrados con `proposal.md`, `design.md`, `tasks.md` y `specs/`: `00-project-bootstrap` hasta `16-web-experience-v2`. |
| **Especificaciones vigentes** | [`openspec/specs/`](./openspec/specs/) | 37 capacidades (*capabilities*) consolidadas en sintaxis EARS y escenarios Given-When-Then. |
| **Decisiones de Arquitectura (ADRs)** | [`docs/adr/`](./docs/adr/) | 15 ADRs cubriendo microservicios, prevención de doble venta, cola virtual, caché, observabilidad (005 y 013), búsqueda, recomendación RAG (007 rev. 2), devoluciones (008 rev. 2), pagos/saga, auth, inventario, RNFs, contrato de eventos de Catalog (014) y hardening web/admin (015). |
| **APIs y Contratos OpenAPI** | [`docs/api/README.md`](./docs/api/README.md) · [`bruno/`](./bruno/) | Los 6 contratos OpenAPI centralizados (`identity`, `catalog`, `ticketing`, `payments`, `recommendation`, `waiting-room`) validados en CI + colecciones ejecutables de Bruno y scripts E2E. |
| **Mockups y Demo Web funcional** | [`docs/mockups/E1-byteticket-mockups.md`](./docs/mockups/E1-byteticket-mockups.md) · [`src/frontend/`](./src/frontend/) | Wireframes, mapa de pantallas/rutas y app BFF **ByteTicket** (Flask 3 + Jinja2 + HTMX + Pico.css) operando contra el Gateway real. |
| **Calidad y Deuda Técnica** | [`E1-Sonar-tech-debt.md`](./docs/tech-debt/E1-Sonar-tech-debt.md) · [`E2-Sonar-tech-debt.md`](./docs/tech-debt/E2-Sonar-tech-debt.md) · [`E3-Sonar-tech-debt.md`](./docs/tech-debt/E3-Sonar-tech-debt.md) | Relevamientos históricos de SonarCloud (Etapa I: PR #1–#8; Etapa II: PR #13–#22; Etapa III: PR #24–#44) con tableros, gráficos SVG, evolución E1→E2→E3 y ejes de remediación. |

### Trazabilidad con los desafíos del enunciado

Leyenda: ✅ implementado · 🟡 parcial · 🔜 planificado.

| Desafío del enunciado | ADR | Etapa | Estado Actual | Evidencia |
| :--- | :-: | :-: | :-: | :--- |
| Que un ticket no se venda dos veces | 002, 011 | I | ✅ | Specs `ticketing-holds` y `ticketing-orders-idempotency` · tests `test_holds_seat_concurrency.py`, `test_holds_zone_concurrency.py` e `test_idempotency_orders.py` |
| Entradas numeradas y no numeradas | 011, 002 | I | ✅ | Spec `catalog-inventory` · test `test_inventory_invariants.py` |
| Arquitectura de microservicios | 001 | I, II y III | ✅ | 7 servicios backend + web aislados por esquema · 16 contratos `import-linter` en verde |
| Bitácora de solicitudes HTTP con medición de tiempos | 005, 013 | I y II | ✅ | Specs `gateway-http-logging` y `observability-stack` · dashboards Grafana (`:3000`), Loki, Alloy y Prometheus |
| Autenticación y roles | 010, 015 | I y III | ✅ | Specs `identity-auth`, `gateway-rbac`, `web-admin-panel` y `web-security-hardening` |
| Pagos y consistencia distribuida | 009, 014 | I, II y III | ✅ | Saga Outbox/Inbox + pasarela simulada + relay Catalog→Ticketing (`06`) + devoluciones Saga (`11`) |
| Estrategias de caché | 004 | II | ✅ | PR #20 / #22 (`07-cache-multicapa`): caché multicapa Look-Aside en Redis con invalidación reactiva en Catalog y Ticketing (98.0% cobertura) |
| Sistema de recomendación | 007 (rev. 2) | II | ✅ | Spec `recommendation-engine` · microservicio `recommendation` (`:8003`, esquema `reco`), RAG vectorial + perfil + LLM, anti-alucinación, Circuit Breaker, opt-out e integración en Gateway y ByteTicket |
| Soportar eventos masivos (colas de venta) | 003 (rev. 3) | III | ✅ | Specs `waiting-room-queue`, `waiting-room-admission`, `ticketing-admission-control` y `web-waiting-room` · microservicio `waiting-room` (`:8004`) · `scripts/e2e_waiting_room.sh` |
| Gestionar devoluciones | 008 (rev. 2), 009 | III | ✅ | Spec `ticketing-refunds` (`11-refunds-saga`) · aprobación administrativa en `/admin` · `scripts/e2e_refund.sh` · `bruno/03-refunds/` |
| Búsquedas por múltiples criterios | 006 (rev. 3) | III | ✅ | PR #24 (`10-search-multicriterio`): `GET /events/search` en Catalog con PostgreSQL FTS (`tsvector` + `unaccent` + `pg_trgm`) y caché 30 s, integrada en Web v2 |
| Stress test y requisitos no funcionales | 012 | I y III | ✅ | ADR 012 *Aceptado* (rev. 2): 5 escenarios k6 + integridad SQL validados (`14-stress-test-rnf`, [informe](./docs/stress-test/README.md)) |

---

## 🧭 Flujo de Trabajo con OpenSpec (Spec-Driven Development)

El desarrollo se rige por **Spec-Driven Development (SDD)** con [OpenSpec](https://openspec.dev/) bajo el modelo **1 Change de OpenSpec = 1 Rama de Git**. Ninguna funcionalidad se codifica sin especificación previa validada y alineada con los ADRs (`openspec/config.yaml`):

```text
  1. Explore          ──▶ Análisis arquitectónico y revisión de docs/adr/
        │
  2. Proposal         ──▶ proposal.md (por qué, alcance, capabilities e impacto)
        │
  3. Specs (Delta)    ──▶ specs/<cap>/spec.md (requisitos EARS + escenarios Given-When-Then)
        │
  4. Design           ──▶ design.md (Arquitectura Hexagonal, decisiones, diagramas y riesgos)
        │
  5. Tasks            ──▶ tasks.md (desglose atómico siguiendo TDD Rojo → Verde)
        │
  6. Apply            ──▶ Implementación + verificación en Docker + marcado de checkboxes
        │
  7. Archive & Sync   ──▶ Sincronización a openspec/specs/ y archivo en openspec/changes/archive/
```

### Changes completados y archivados

| # | Change Archivado | Etapa | Capacidades Sincronizadas |
| :-: | :--- | :-: | :--- |
| 00 | [`2026-11-20-00-project-bootstrap`](./openspec/changes/archive/2026-11-20-00-project-bootstrap/) | I | `gateway-health` |
| 01 | [`2026-11-23-01-auth-gateway`](./openspec/changes/archive/2026-11-23-01-auth-gateway/) | I | `identity-auth`, `gateway-rbac`, `gateway-http-logging` |
| 02 | [`2026-11-23-02-catalog-events`](./openspec/changes/archive/2026-11-23-02-catalog-events/) | I | `catalog-events`, `catalog-inventory` |
| 03 | [`2026-11-23-03-ticketing-checkout`](./openspec/changes/archive/2026-11-23-03-ticketing-checkout/) | I | `ticketing-holds`, `ticketing-orders-idempotency`, `ticketing-checkout-saga`, `payments-gateway` |
| 04 | [`2026-11-25-04-web`](./openspec/changes/archive/2026-11-25-04-web/) | I | `web-app-runtime`, `web-event-browsing`, `web-gateway-client`, `web-owner-events`, `web-session-auth`, `web-ticket-purchase` |
| 05 | [`2026-12-04-05-docker-reproducible`](./openspec/changes/archive/2026-12-04-05-docker-reproducible/) | I | `local-environment` |
| 06 | [`2026-12-12-06-catalog-ticketing-relay`](./openspec/changes/archive/2026-12-12-06-catalog-ticketing-relay/) | II | `catalog-event-relay`, `ticketing-catalog-sync`, `ticketing-availability` (nuevas); `catalog-events`, `gateway-rbac`, `ticketing-holds`, `ticketing-orders-idempotency` (ampliadas) |
| 07 | [`2026-12-12-07-cache-multicapa`](./openspec/changes/archive/2026-12-12-07-cache-multicapa/) | II | `cache-infrastructure`, `catalog-read-cache`, `catalog-cache-invalidation` (nuevas); `ticketing-availability`, `ticketing-holds`, `ticketing-orders-idempotency` (ampliadas) |
| 08 | [`2026-12-12-08-recommendations-service`](./openspec/changes/archive/2026-12-12-08-recommendations-service/) | II | `recommendation-engine` |
| 09 | [`2026-12-12-09-observability-logs-dashboard`](./openspec/changes/archive/2026-12-12-09-observability-logs-dashboard/) | II | `observability-stack` (nueva); `local-environment` (ampliada) |
| 10 | [`2026-12-13-10-search-multicriterio`](./openspec/changes/archive/2026-12-13-10-search-multicriterio/) | III | `catalog-event-search`, `catalog-search-cache` (nuevas); `gateway-rbac` (ampliada) |
| 11 | [`2026-12-13-11-refunds-saga`](./openspec/changes/archive/2026-12-13-11-refunds-saga/) | III | `ticketing-refunds` (nueva); `gateway-rbac` (ampliada) |
| 12 | [`2026-12-13-12-virtual-waiting-room`](./openspec/changes/archive/2026-12-13-12-virtual-waiting-room/) | III | `waiting-room-queue`, `waiting-room-admission`, `ticketing-admission-control` (nuevas); `catalog-events`, `catalog-event-relay`, `gateway-rbac` (ampliadas) |
| 13 | [`2026-12-13-13-web-v2-admin-hardening`](./openspec/changes/archive/2026-12-13-13-web-v2-admin-hardening/) | III | `web-admin-panel`, `web-security-hardening` (nuevas); `web-app-runtime`, `web-gateway-client`, `web-session-auth` (ampliadas) |
| 14 | [`2026-12-13-14-stress-test-rnf`](./openspec/changes/archive/2026-12-13-14-stress-test-rnf/) | III | `stress-test-suite`, `stress-test-integrity` (nuevas); `observability-stack` (ampliada) |
| 15 | [`2026-12-13-15-gateway-connection-pool`](./openspec/changes/archive/2026-12-13-15-gateway-connection-pool/) | III | `gateway-upstream-pooling` (nueva) |
| 16 | [`2026-12-13-16-web-experience-v2`](./openspec/changes/archive/2026-12-13-16-web-experience-v2/) | III | `web-waiting-room` (nueva); `gateway-rbac`, `identity-auth`, `web-admin-panel`, `web-event-browsing`, `web-gateway-client`, `web-owner-events`, `web-ticket-purchase` (ampliadas) |

---

## 🔄 Flujo de GitHub y Automatización (GitHub Actions)

Cada Pull Request hacia `Development` o `main` dispara automáticamente el pipeline secuencial definido en [`.github/workflows/pr-pipeline.yml`](./.github/workflows/pr-pipeline.yml). Los jobs están encadenados con `needs:` para ahorrar cómputo y evitar analizar código roto:

```text
  PR abierto / actualizado (no draft) hacia Development o main
        │
        ▼
  ┌──────────────────────────────────────────────────────────────────────┐
  │ 1. Run Tests (Ubuntu + Postgres 16 + Redis 7 + RabbitMQ 3)          │
  │    • ruff check .  &  lint-imports (Arquitectura Hexagonal)          │
  │    • openapi-spec-validator sobre los 6 docs/api/*.openapi.yaml      │
  │    • pytest --cov=src/backend --cov-report=xml (REQUIRE_INTEGRATION) │
  │    • pytest -q en src/frontend (ByteTicket)                          │
  │    • Publica artefacto coverage.xml                                  │
  └──────────────────────────────────────────────────────────────────────┘
        │  (solo si pasa 100%)
        ▼
  ┌──────────────────────────────────────────────────────────────────────┐
  │ 2. SonarCloud Analysis                                               │
  │    • Descarga coverage.xml y ejecuta SonarSource/sonarcloud-action   │
  │    • Evalúa Quality Gate (cobertura ≥ 80%, duplicación ≤ 3%, seg.)   │
  └──────────────────────────────────────────────────────────────────────┘
        │  (solo si pasa SonarCloud)
        ▼
  ┌──────────────────────────────────────────────────────────────────────┐
  │ 3. Gemini PR Review (scripts/ci/gemini_pr_review.py)                 │
  │    • Filtra el diff a src/ (acotado a 30.000 chars sin lockfiles)    │
  │    • Publica revisión estática automática comentando el PR           │
  └──────────────────────────────────────────────────────────────────────┘
        │
        ▼
    Revisión humana cruzada + Merge a Development (y promoción a main)
```

---

## 🌿 Políticas de Branches, PRs y Commits

Todas las reglas de gobernanza están formalizadas en [`CONTRIBUTE.md`](./CONTRIBUTE.md):

- **Ramas principales protegidas:** `main` (cortes estables de entrega) y `Development` (integración continua). Prohibido el *push* directo; todo entra mediante Pull Request.
- **Nomenclatura de ramas de trabajo** (siempre desde `Development`):
  - `E{N}-feature/<nombre-descriptivo>` (ej. `E1-feature/03-ticketing-checkout`, `E1-feature/04-web`).
  - `E{N}-fix/<nombre-descriptivo>` (ej. `E1-fix/tech-debt-remediation`).
  - `docs/<nombre-descriptivo>` para cambios exclusivos de documentación.
- **Sistema de Carriles (*Lanes*):**
  - **Lane Docs / ADR:** cambios exclusivos en `docs/`, `openspec/` o `.md`. No requiere Issue previo; revisión ágil.
  - **Lane Code / Feat / Fix:** cambios en `src/`, Dockerfiles o CI. Exige **Issue previo en GitHub**, CI + SonarCloud en verde y **doble aprobación** (Bot IA + Revisor Humano).
- **Revisores de código (`CODEOWNERS`):** `@jgelvez` y `@MAF1984`.
- **Política de IA y Mitigación de *Bus Factor*:** los agentes de IA asisten el diseño y la implementación, pero la autoría y responsabilidad son del equipo. Ningún PR se aprueba si el desarrollador no comprende y puede defender el *diff* completo.
- **Estándar de commits ([Conventional Commits](https://www.conventionalcommits.org/)):** `<tipo>(<alcance>): <descripción>` usando `feat`, `fix`, `docs`, `test`, `refactor`, `chore`, `ci`.

---

## 📊 Bitácora y Relevamiento de Calidad / Deuda Técnica

### 📓 Bitácora de Proyecto
- **Documento en el repositorio:** [`docs/bitacora.md`](./docs/bitacora.md)

Documenta el setup de OpenSpec, la configuración de protección de ramas y CI, la tabla de trazabilidad de los **15 ADRs** contra los desafíos del enunciado, la estrategia de trabajo en paralelo y la cronología detallada de las Etapas I, II y III.

### 🛡️ Relevamiento de Calidad y Deuda Técnica (SonarCloud)
- **Informe Etapa I (PR #1 → #8):** [`docs/tech-debt/E1-Sonar-tech-debt.md`](./docs/tech-debt/E1-Sonar-tech-debt.md)
- **Informe Etapa II (PR #13 → #22):** [`docs/tech-debt/E2-Sonar-tech-debt.md`](./docs/tech-debt/E2-Sonar-tech-debt.md)
- **Informe Etapa III (PR #24 → #44):** [`docs/tech-debt/E3-Sonar-tech-debt.md`](./docs/tech-debt/E3-Sonar-tech-debt.md)

De **Etapa I → Etapa III** los issues totales se redujeron un **81.3%** (`80` → `32` → **`15`**), los bugs llegaron a **`0`** (`1` → `4` → **`0`**), los *blockers* a **`0`** (`10` → `4` → **`0`**), las vulnerabilidades bajaron un **86.0%** (`43` → `10` → **`6`**), el Quality Gate en verde subió al **`92.3%`** (`12/13` PRs) y la cobertura promedio alcanzó **`96.0%`** (incluyendo `src/frontend/web_app` desde PR #40, cerrando PR #40 y PR #43 con **`0` issues**). Los tres informes incluyen tableros, gráficos SVG y ejes priorizados de remediación.

---

## 📂 Estructura del Repositorio e Índice Documental

```text
UNLP-Tp-Topicos-2/
├── .agents/skills/                # Skills de OpenSpec para agentes (SDD asistido por IA)
├── .claude/skills/                # Skills de OpenSpec para Claude Code
├── .github/
│   ├── CODEOWNERS                 # Revisores: @jgelvez y @MAF1984
│   └── workflows/pr-pipeline.yml  # CI: lint, OpenAPI, tests, Sonar y Gemini
├── bruno/                         # Colecciones HTTP ejecutables (auth, catálogo y devoluciones)
├── docker/
│   ├── init-db/                   # Esquemas y roles por servicio
│   ├── observability/             # Loki, Alloy, Prometheus y dashboards de Grafana
│   └── test-runner.Dockerfile     # Runner de pruebas (--profile test)
├── docs/
│   ├── adr/                       # 15 ADRs
│   ├── api/                       # 6 contratos OpenAPI + índice
│   ├── assets/                    # Diagramas SVG de arquitectura y observabilidad
│   ├── mockups/                   # Wireframes y recorrido de la demo
│   ├── stress-test/               # Informe de pruebas de estrés (ADR 012) y gráficos SVG
│   ├── tech-debt/                 # Informes de SonarCloud (E1, E2 y E3) y gráficos SVG
│   └── bitacora.md                # Bitácora del proyecto (Etapas I, II y III)
├── openspec/
│   ├── config.yaml                # Contexto y reglas SDD
│   ├── changes/archive/           # 17 changes archivados
│   └── specs/                     # 37 specs vigentes
├── scripts/                       # setup (incl. seed_demo_events.py), test, reset, stress (.sh/.bat), stress/ (k6 + SQL), e2e_*.sh, ci/
├── src/
│   ├── backend/                   # gateway, identity, catalog, ticketing, payments, recommendation, waiting_room, e2e y tests
│   └── frontend/                  # ByteTicket Web v2 (Flask + HTMX) y sus tests
├── .env.example                   # Variables de entorno de referencia (opcional)
├── .gitattributes                 # Finales de línea (.sh y .md en LF, .bat en CRLF)
├── CONTRIBUTE.md                  # Guía de contribución
├── LICENSE                        # Licencia MIT
├── docker-compose.yml             # Orquestación del proyecto byteticket-tp2
├── pyproject.toml                 # Ruff, import-linter y pytest
└── sonar-project.properties       # Cobertura y exclusiones de SonarCloud
```

### 📚 Índice Completo de Documentación

| Categoría | Documentos |
| :--- | :--- |
| **Gobernanza y Bitácora** | [`CONTRIBUTE.md`](./CONTRIBUTE.md) · [`docs/bitacora.md`](./docs/bitacora.md) · [`openspec/config.yaml`](./openspec/config.yaml) |
| **Calidad, Estrés y Deuda Técnica** | [`docs/stress-test/README.md`](./docs/stress-test/README.md) · [`E1-Sonar-tech-debt.md`](./docs/tech-debt/E1-Sonar-tech-debt.md) · [`E2-Sonar-tech-debt.md`](./docs/tech-debt/E2-Sonar-tech-debt.md) · [`E3-Sonar-tech-debt.md`](./docs/tech-debt/E3-Sonar-tech-debt.md) · [`sonar-project.properties`](./sonar-project.properties) |
| **Contratos API y Pruebas** | [`docs/api/README.md`](./docs/api/README.md) · [`identity.openapi.yaml`](./docs/api/identity.openapi.yaml) · [`catalog.openapi.yaml`](./docs/api/catalog.openapi.yaml) · [`ticketing.openapi.yaml`](./docs/api/ticketing.openapi.yaml) · [`payments.openapi.yaml`](./docs/api/payments.openapi.yaml) · [`recommendation.openapi.yaml`](./docs/api/recommendation.openapi.yaml) · [`waiting-room.openapi.yaml`](./docs/api/waiting-room.openapi.yaml) · [`bruno/`](./bruno/) |
| **Mockups y Guías de Servicios** | [`docs/mockups/E1-byteticket-mockups.md`](./docs/mockups/E1-byteticket-mockups.md) · [`src/frontend/README.md`](./src/frontend/README.md) · [`gateway`](./docs/api/gateway.md) · [`identity`](./docs/api/identity.md) · [`catalog`](./docs/api/catalog.md) · [`ticketing`](./docs/api/ticketing.md) · [`payments`](./docs/api/payments.md) · [`recommendation`](./docs/api/recommendation.md) · [`waiting-room`](./docs/api/waiting-room.md) |
| **ADRs — Etapa I (Core)** | [`001 Microservicios`](./docs/adr/001-Arquitectura%20base%20de%20microservicios.md) · [`002 Doble venta`](./docs/adr/002-Prevención%20de%20doble%20venta%20%28idempotencia%20y%20concurrencia%29.md) · [`005 Observabilidad`](./docs/adr/005-Observabilidad,%20bitácora%20de%20solicitudes%20HTTP%20y%20auditoría.md) · [`009 Pagos/Saga/Outbox`](./docs/adr/009-Pagos,%20Saga%20y%20Outbox.md) · [`010 Auth y RBAC`](./docs/adr/010-Autenticación%20y%20autorización.md) · [`011 Inventario`](./docs/adr/011-Modelo%20de%20inventario%20numerado%20y%20no%20numerado.md) · [`014 Eventos de Catalog`](./docs/adr/014-Contrato%20de%20eventos%20de%20Catalog%20y%20su%20consumo.md) |
| **ADRs — Etapas II y III** | [`003 Sala virtual`](./docs/adr/003-Sala%20de%20espera%20virtual%20para%20eventos%20masivos.md) · [`004 Caché multicapa`](./docs/adr/004-Estrategia%20de%20caché%20multicapa.md) · [`006 Búsqueda FTS`](./docs/adr/006-Búsqueda%20multicriterio.md) · [`007 Recomendaciones (RAG)`](./docs/adr/007-Sistema%20de%20recomendaciones.md) · [`008 Devoluciones`](./docs/adr/008-Devoluciones.md) · [`012 RNFs y Stress`](./docs/adr/012-Requisitos%20no%20funcionales%20cuantificados.md) · [`013 Observabilidad`](./docs/adr/013-Stack%20de%20agregación%20de%20logs,%20métricas%20y%20dashboard%20de%20observabilidad.md) · [`015 Hardening Web y Admin`](./docs/adr/015-Hardening%20de%20seguridad%20y%20panel%20admin%20de%20ByteTicket%20Web.md) |

---

## 🎯 Roadmap del Proyecto

- ✅ **Etapa I — Core del Negocio:** Microservicios base, Auth ES256/RBAC, Catálogo numerado/general, Checkout con holds/locks/idempotencia, Saga de pagos vía RabbitMQ + Outbox, Bitácora HTTP, Demo Web ByteTicket y entorno Docker 100% reproducible.
- ✅ **Etapa II — Observabilidad, Caché e Inteligencia:**
  - ✅ Stack de observabilidad Grafana (`:3000`) + Loki + Alloy + Prometheus y propagación W3C `traceparent` (ADR 013, `09-observability-logs-dashboard`).
  - ✅ Relay de eventos de Catalog a Ticketing y disponibilidad en tiempo real (ADR 014, `06-catalog-ticketing-relay`).
  - ✅ Estrategia de caché multicapa Look-Aside en Redis con invalidación reactiva (`07-cache-multicapa`, ADR 004).
  - ✅ Motor de recomendaciones semánticas con RAG vectorial híbrido + perfil de compras + LLM con salida estructurada y degradación a top-k (`08-recommendations-service`, ADR 007 rev. 2).
- ✅ **Etapa III — Escalabilidad, Resiliencia y Hardening:** ✅ búsqueda multicriterio FTS (`10-search-multicriterio`, ADR 006), ✅ sala de espera virtual FIFO con tokens de admisión (`12-virtual-waiting-room`, ADR 003 rev. 3), ✅ devoluciones con aprobación administrativa, auditoría y Saga (`11-refunds-saga`, ADR 008 rev. 2), ✅ pool de conexiones en API Gateway (`15-gateway-connection-pool`), ✅ suite de pruebas de estrés k6 + validación de RNFs (`14-stress-test-rnf`, ADR 012 Aceptado — ver [`docs/stress-test/README.md`](./docs/stress-test/README.md)), ✅ hardening de seguridad web (CSRF, lock distribuido en Redis multi-worker, panel `/admin` e incorporación de `src/frontend/web_app` a SonarCloud — `13-web-v2-admin-hardening`, [ADR 015](./docs/adr/015-Hardening%20de%20seguridad%20y%20panel%20admin%20de%20ByteTicket%20Web.md)) y ✅ experiencia ByteTicket Web v2 (`16-web-experience-v2`: diseño oscuro v2, búsqueda FTS, disponibilidad real de asientos/zonas, `Mis tickets` persistente, sala de espera virtual web y `GET /admin/users` para gestionar usuarios por correo).

---

## 📜 Licencia

Distribuido bajo la licencia **MIT**. © 2026 **Mariano Fleming** y **Julián Gelvez**. Ver [`LICENSE`](./LICENSE).
