# 📓 Bitácora de Proyecto — ByteTicket (Etapas I, II y III)

> **Proyecto:** ByteTicket — Plataforma de Venta de Tickets para Eventos  
> **Carrera:** Maestría y Especialización en Ingeniería de Software (UNLP)  
> **Curso de Postgrado:** Tópicos de Ingeniería de Software 2  
> **Docentes:** Dr. Luis Mariano Bibbó (UNLP), Dr. Andrés Díaz Pace (ISISTAN), Dr. Joaquín Bogado (UNLP)  
> **Integrantes:** Mariano Fleming, Julián Gelvez  
> **Repositorio:** [github.com/MAF1984/UNLP-Tp-Topicos-2](https://github.com/MAF1984/UNLP-Tp-Topicos-2)  
> **Documento de trabajo original:** [Google Docs — Bitácora de Proyecto](https://docs.google.com/document/d/15wMlWGQL7FmpNjioLAo_E7KmSwefXekEv4LDiIRxbq4/edit)

---

## 1. Propósito de esta Bitácora

Este documento registra de manera cronológica y trazable las decisiones metodológicas, arquitectónicas, de infraestructura y de ingeniería tomadas durante el desarrollo de **ByteTicket** (**Etapa I — Core del Negocio**, **Etapa II — Observabilidad, Caché e Inteligencia** y **Etapa III — Escalabilidad, Resiliencia y Cierre**). Combina el registro vivo mantenido durante el desarrollo con la evidencia verificable en el repositorio (ADRs, *changes* archivados de OpenSpec, Pull Requests, contratos OpenAPI y análisis estático en SonarCloud).

---

## 2. Metodología y Setup Inicial

### 2.1. Spec-Driven Development (SDD) con OpenSpec
El equipo adoptó **Spec-Driven Development** utilizando [OpenSpec](https://openspec.dev/) junto con agentes de IA (Claude / Gemini) integrados al flujo de trabajo:
1. Instalación de OpenSpec CLI (`npm install -g @fission-ai/openspec@latest`) e inicialización (`openspec init`) en la raíz del repositorio.
2. Definición de `openspec/config.yaml` con el contexto del dominio, el roadmap en **3 etapas incrementales** (Etapa I: Core; Etapa II: Caché y Recomendación; Etapa III: Escalabilidad, Colas, Devoluciones, Búsqueda y Stress Test), el stack tecnológico y las reglas de Git/calidad.
3. Adopción del modelo **1 Change de OpenSpec = 1 Rama de Git (`E{N}-feature/<change>`, `E{N}-fix/...` y `E{N}-docs/archive-*`)** siguiendo el ciclo:
   `explore` → `proposal` → `design` → `specs` (sintaxis EARS + Given-When-Then) → `tasks` (TDD) → `apply` → `archive`.

### 2.2. Gobernanza, Protección de Ramas y Pipeline de CI
Desde el inicio se configuraron reglas estrictas de gobernanza (formalizadas en [CONTRIBUTE.md](../CONTRIBUTE.md)):
- **Ramas protegidas:** `main` (entregas estables) y `Development` (integración continua), sin *push* directo.
- **Sistema de Carriles (Lanes):** *Lane Docs / ADR* (cambios de documentación/specs) vs. *Lane Code / Feat / Fix* (Issue obligatorio, CI en verde y doble revisión: Bot IA + Revisor Humano).
- **Mitigación de Bus Factor:** Política explícita de comprensión y defensa humana de todo *diff* asistido por IA.
- **Pipeline secuencial en GitHub Actions (`.github/workflows/pr-pipeline.yml`):**
  1. Servicios efímeros de prueba: PostgreSQL 16, Redis 7 (×3: `redis`, `redis-cache`, `redis-queue`) y RabbitMQ 3.
  2. Linters y verificación de arquitectura: `ruff check .` y `lint-imports` (16 contratos de Arquitectura Hexagonal).
  3. Validación de los **6 contratos OpenAPI** con `openapi-spec-validator`.
  4. Tests unitarios y de integración con `pytest --cov=src/backend --cov-report=xml` + tests del frontend (`src/frontend/tests` con `coverage-frontend.xml` desde ADR 015).
  5. Escaneo de calidad y seguridad en **SonarCloud** (Quality Gate).
  6. Revisión automática de código por **Gemini PR Review** (`scripts/ci/gemini_pr_review.py`).

---

## 3. Definición de Arquitectura y Trazabilidad de ADRs

Antes de codificar el core de negocio se realizó una fase de exploración arquitectónica que dio origen a los **12 Architecture Decision Records (ADRs)** iniciales, a los que en las Etapas II y III se sumaron los **ADRs 013, 014 y 015** y revisiones formales (`003 rev. 3`, `006 rev. 3`, `007 rev. 2`, `008 rev. 2` y `012 rev. 2`), totalizando **15 ADRs** en [`docs/adr/`](./adr/):

| ADR | Decisión Arquitectónica | Etapa | Desafío del Enunciado |
| :---: | :--- | :---: | :--- |
| [001](./adr/001-Arquitectura%20base%20de%20microservicios.md) | Arquitectura base de microservicios (Hexagonal + esquemas aislados) | I | Arquitectura de microservicios |
| [002](./adr/002-Prevención%20de%20doble%20venta%20%28idempotencia%20y%20concurrencia%29.md) | Prevención de doble venta (holds, locks e `Idempotency-Key`) | I | Garantizar que un ticket no se venda dos veces |
| [003](./adr/003-Sala%20de%20espera%20virtual%20para%20eventos%20masivos.md) | Sala de espera virtual FIFO con tokens de admisión | III | Soportar eventos masivos (colas de venta) |
| [004](./adr/004-Estrategia%20de%20caché%20multicapa.md) | Estrategia de caché multicapa (Look-Aside en Redis) | II | Estrategias de caché |
| [005](./adr/005-Observabilidad,%20bitácora%20de%20solicitudes%20HTTP%20y%20auditoría.md) | Observabilidad, bitácora HTTP (`X-Request-ID`, latencia) y auditoría | I | Bitácora de solicitudes HTTP con medición de tiempos |
| [006](./adr/006-Búsqueda%20multicriterio.md) | Búsqueda multicriterio (modelo de datos en E1, FTS en E3) | I / III | Búsquedas por múltiples criterios |
| [007](./adr/007-Sistema%20de%20recomendaciones.md) | Sistema de recomendaciones semánticas (rev. 2: RAG vectorial híbrido + perfil + LLM con degradación a top-k) | II | Sistema de recomendación |
| [008](./adr/008-Devoluciones.md) | Devoluciones con aprobación administrativa y saga | III | Gestionar devoluciones |
| [009](./adr/009-Pagos,%20Saga%20y%20Outbox.md) | Pagos asíncronos, Saga compensatoria, Outbox e Inbox | I / III | Pagos y consistencia distribuida |
| [010](./adr/010-Autenticación%20y%20autorización.md) | Autenticación JWT (ES256/JWKS), refresh rotation y RBAC | I | Autenticación y roles |
| [011](./adr/011-Modelo%20de%20inventario%20numerado%20y%20no%20numerado.md) | Modelo de inventario numerado (asientos) y no numerado (zonas) | I | Entradas numeradas y no numeradas |
| [012](./adr/012-Requisitos%20no%20funcionales%20cuantificados.md) | Requisitos no funcionales cuantificados y plan de stress test | I / III | Stress test y RNFs |
| [013](./adr/013-Stack%20de%20agregación%20de%20logs,%20métricas%20y%20dashboard%20de%20observabilidad.md) | Stack de agregación de logs, métricas y dashboard (**Grafana + Loki + Alloy + Prometheus**) | II | Observabilidad centralizada y métricas HTTP (complementa ADR 005) |
| [014](./adr/014-Contrato%20de%20eventos%20de%20Catalog%20y%20su%20consumo.md) | Contrato de eventos de Catalog (`published`, `updated`, `cancelled`) y su consumo | II | Desacoplamiento Catalog → Ticketing / Recommendation |
| [015](./adr/015-Hardening%20de%20seguridad%20y%20panel%20admin%20de%20ByteTicket%20Web.md) | Hardening de seguridad (CSRF, lock Redis multi-worker), panel `/admin` y SonarCloud en ByteTicket Web | III | Seguridad, escalado horizontal web y operación administrativa |

---

## 4. Organización del Trabajo en Equipo (Paralelismo en 2 Rondas)

Para trabajar en paralelo entre los dos integrantes sin bloqueos ni conflictos en el mismo dominio, la Etapa I se organizó tras la Iteración Cero en dos rondas:

- **Iteración Cero (`00-project-bootstrap`):** Base común de gobernanza, Docker Compose, esquemas PostgreSQL y API Gateway base.
- **Ronda 1 — Fundaciones y Catálogo:**
  - `E1-feature/01-auth-gateway`: Identity Service (JWT/JWKS, refresh tokens) y RBAC en API Gateway.
  - `E1-feature/02-catalog-events`: Catalog Service (eventos, secciones numeradas/generales e inventario inmutable tras publicación).
- **Ronda 2 — Core Transaccional y Demo Web:**
  - `E1-feature/03-ticketing-checkout`: Ticketing Service + Payments Service (holds con TTL, órdenes idempotentes, concurrencia y saga compensatoria vía RabbitMQ + Outbox/Inbox).
  - `E1-feature/04-web`: Demo web **ByteTicket** (Flask 3 + Jinja2 + HTMX como BFF sobre el Gateway).

---

## 5. Cronología de Implementación (Etapa I)

### Hito 0 — Setup inicial y ADRs (PR #1 y PR #2)
- Configuración inicial del repositorio y prueba del pipeline de GitHub Actions (**PR #1**).
- Incorporación formal de los 12 ADRs en `docs/adr/` y reorganización de la estructura del repositorio (**PR #2**).

### Hito 1 — `00-project-bootstrap` (PR #3)
- **Archivo histórico:** [`openspec/changes/archive/2026-11-20-00-project-bootstrap/`](../openspec/changes/archive/2026-11-20-00-project-bootstrap/)
- **Logros:**
  - `CONTRIBUTE.md`, `.gitignore`, `docker-compose.yml` y `docker/init-db/01-init-schemas.sql` creando los 5 esquemas aislados (`identity`, `catalog`, `ticketing`, `payments`, `reco`).
  - API Gateway base en Arquitectura Hexagonal (`src/backend/gateway/`) con endpoint `GET /health` verificando Postgres, Redis y RabbitMQ, y middleware de logging estructurado JSON con `X-Request-ID` y latencia.
  - Primer ciclo TDD completo (Rojo → Verde) y validación con Ruff y SonarCloud.

### Hito 2 — `01-auth-gateway` (PR #5)
- **Archivo histórico:** [`openspec/changes/archive/2026-11-23-01-auth-gateway/`](../openspec/changes/archive/2026-11-23-01-auth-gateway/)
- **Logros:**
  - Microservicio **Identity** (`src/backend/identity/`): registro, login, emisión de JWT ES256, endpoint `/.well-known/jwks.json`, rotación de refresh tokens con detección de reutilización y gestión de roles (`client`, `event_owner`, `admin`).
  - **API Gateway RBAC:** verificación de JWT contra JWKS, propagación de identidad y políticas de acceso por ruta y rol.
  - Contrato OpenAPI (`docs/api/identity.openapi.yaml`) y colección ejecutable de Bruno (`bruno/01-auth-gateway/`).

### Hito 3 — `02-catalog-events` (PR #6)
- **Archivo histórico:** [`openspec/changes/archive/2026-11-23-02-catalog-events/`](../openspec/changes/archive/2026-11-23-02-catalog-events/)
- **Logros:**
  - Microservicio **Catalog** (`src/backend/catalog/`): ciclo de vida de eventos (`DRAFT` → `PUBLISHED` → `CANCELLED`), control estricto de *ownership* por `event_owner`, secciones numeradas (filas/asientos) y zonas generales con ajuste de capacidad.
  - Inmutabilidad del layout de asientos tras publicación (respuesta `409 Conflict`).
  - Contrato OpenAPI (`docs/api/catalog.openapi.yaml`) y colección ejecutable de Bruno (`bruno/02-catalog-events/`).

### Hito 4 — `03-ticketing-checkout` (PR #4)
- **Archivo histórico:** [`openspec/changes/archive/2026-11-23-03-ticketing-checkout/`](../openspec/changes/archive/2026-11-23-03-ticketing-checkout/)
- **Logros:**
  - Microservicios **Ticketing** (`src/backend/ticketing/`) y **Payments** (`src/backend/payments/`):
    - Retención temporal de entradas (*holds* con TTL de 10 minutos) previniendo doble venta mediante locks transaccionales.
    - Creación idempotente de órdenes (`Idempotency-Key`).
    - Saga de pago asíncrona con patrón **Outbox/Inbox** sobre PostgreSQL y mensajería en **RabbitMQ**.
    - Pasarela de pagos simulada configurable (`MOCK_GATEWAY_BEHAVIOR`: `success`, `reject`, `timeout`, `late_confirmation`) para demostrar compensaciones y pagos tardíos (`FAILED_LATE_PAYMENT`).
  - Contratos OpenAPI (`docs/api/ticketing.openapi.yaml`, `docs/api/payments.openapi.yaml`) y script E2E (`scripts/e2e_checkout.sh`).
  - **Mejoras de CI y Calidad resueltas en este hito:**
    - Corrección de migraciones Alembic sobre base limpia en CI (`CREATE SCHEMA IF NOT EXISTS` con commit explícito).
    - Unificación del reporte de cobertura (`pytest --cov=src/backend --cov-report=xml`) y descarga del artefacto en el job de SonarCloud, elevando la cobertura reportada al **89.5%**.
    - Optimización del revisor IA (`scripts/ci/gemini_pr_review.py`) filtrando el *diff* a `src/` con límite de 30,000 caracteres para evitar desbordamiento por *lockfiles*.

### Hito 5 — `04-web` (Demo Web ByteTicket — PR #8)
- **Archivo histórico:** [`openspec/changes/archive/2026-11-25-04-web/`](../openspec/changes/archive/2026-11-25-04-web/)
- **Logros:**
  - Aplicación web **ByteTicket** (`src/frontend/`) construida con **Flask 3 + Jinja2 + HTMX + Pico.css** bajo patrón **BFF** (el navegador solo habla con ByteTicket y los JWT nunca llegan al cliente).
  - Sesiones almacenadas en **Redis** con cookie opaca `HttpOnly` y serialización del refresh token.
  - Flujos funcionales completos para **Cliente** (registro, login, catálogo, detalle, mapa de asientos, hold con cuenta regresiva, confirmación de compra con polling HTMX del estado de pago y *Mis tickets*) y **Organizador** (creación de eventos, carga de secciones numeradas/generales y publicación).
  - Herramienta puente `catalog_to_seed.py` para sincronizar eventos publicados hacia Ticketing durante la demo de Etapa I (hasta implementar el relay de Catalog en Etapa II).
  - Cierre con **0 issues** reportados en SonarCloud (`Grade A` en Reliability, Security y Maintainability) y dependencias pineadas con hashes (`requirements.lock` + `--only-binary :all:`).

### Hito 6 — `05-docker-reproducible` y Cierre Documental de Etapa I
- **Archivo histórico:** [`openspec/changes/archive/2026-12-04-05-docker-reproducible/`](../openspec/changes/archive/2026-12-04-05-docker-reproducible/)
- **Logros:**
  - Arranque reproducible sin pasos manuales: Ticketing y Payments aplican `alembic upgrade head` al iniciar, servicio idempotente `db-roles`, nombre de proyecto fijo (`byteticket-tp2`) y scripts multiplataforma `scripts/setup.{sh,bat}` y `scripts/reset.{sh,bat}`.
  - Runner unificado de pruebas en Docker (`docker/test-runner.Dockerfile` + servicio `test-runner` bajo `profiles: ["test"]`) invocado por `scripts/test.sh` y `scripts/test.bat` para correr linters (`ruff`, `lint-imports`), validación de los 4 contratos OpenAPI, suite completa del backend y suite del frontend con un solo comando local.
  - Centralización de los 4 contratos OpenAPI en [`docs/api/`](./api/README.md) (`identity`, `catalog`, `ticketing`, `payments`) y documentación de mockups/recorrido visual en [`docs/mockups/E1-byteticket-mockups.md`](./mockups/E1-byteticket-mockups.md).

---

## 6. Relevamiento de Calidad y Deuda Técnica

Al finalizar el desarrollo funcional de la Etapa I se realizó un relevamiento consolidado de todos los reportes históricos de **SonarCloud** (PR #1 a PR #8), documentado con tablero comparativo y gráficos estadísticos en:
- 👉 [**Reporte de Deuda Técnica SonarCloud — Etapa I**](./tech-debt/E1-Sonar-tech-debt.md)

### Principales ejes de remediación identificados para el cierre/Etapa II
1. **Seguridad (`BLOCKER`):** Eliminar contraseñas hardcodeadas de desarrollo en archivos de configuración/sesión y reemplazar binding `0.0.0.0` por variable de entorno.
2. **Confiabilidad (`CRITICAL`):** Corregir el uso de `assert` dentro de `try/except AssertionError` en el middleware del Gateway.
3. **Mantenibilidad (`CRITICAL`):** Reducir la complejidad cognitiva en `inventory_service.py`, `event_service.py` y `middleware.py`.
4. **Hardening de builds y Docker (`MAJOR`/`MINOR`):** Extender la instalación con lockfile + `--only-binary :all:` (ya aplicada en `04-web`) a los Dockerfiles del backend y ejecutar contenedores con usuario no-root.
5. **Backlog funcional hacia Etapa II y III:**
   - Relay de eventos `catalog.event.published.v1` de Catalog hacia Ticketing (retirando `catalog_to_seed.py`).
   - Endpoint de disponibilidad de asientos/zonas e historial persistente de órdenes por usuario.
   - Bloqueo distribuido en Redis para escalado multi-worker del BFF y token CSRF explícito en el frontend definitivo (Etapa III).
   - Estrategias de caché multicapa (ADR 004) y motor de recomendaciones (ADR 007) en Etapa II.

---

## 7. Avance de Etapa II — Observabilidad, Caché e Inteligencia

Al igual que en la Etapa I, el trabajo de Etapa II se organizó en **2 rondas en paralelo** para evitar bloqueos entre los integrantes:

- **Ronda 1:**
  - `E2-feature/06-catalog-ticketing-relay` (Julián): publicación de eventos `catalog.event.{published,updated,cancelled}.v1` en `ticketera.events` y relay hacia Ticketing.
  - `E2-feature/09-observability-logs-dashboard` (Mariano): observabilidad transversal y dashboards pre-provisionados en Grafana (ADR 013).
- **Ronda 2:**
  - `E2-feature/07-cache-multicapa` (Julián): caché Look-Aside en Redis con invalidación reactiva (ADR 004).
  - `E2-feature/08-recommendations-service` (Mariano): microservicio de recomendaciones semánticas RAG vectorial + perfil + LLM (ADR 007 rev. 2).

### Hito 7 — `09-observability-logs-dashboard` (Observabilidad Transversal y Grafana — PR #13)
- **Archivo histórico:** [`openspec/changes/archive/2026-12-12-09-observability-logs-dashboard/`](../openspec/changes/archive/2026-12-12-09-observability-logs-dashboard/)
- **Logros:**
  - Formalización del [ADR 013](./adr/013-Stack%20de%20agregación%20de%20logs,%20métricas%20y%20dashboard%20de%20observabilidad.md) complementando ADR 005.
  - Unificación de logs JSON estructurados, propagación W3C `traceparent` + `X-Request-ID` y métricas Prometheus `/metrics` (con `CollectorRegistry` aislado por servicio y puerto interno `9100` en Gateway) en los 6 servicios (`web`, `gateway`, `identity`, `catalog`, `ticketing`, `payments`) y hacia Outbox/RabbitMQ.
  - Incorporación de `loki`, `alloy`, `prometheus` y `grafana` (`:3000`, acceso anónimo `Viewer`, activo en `scripts/setup.{sh,bat}`) en `docker-compose.yml` con 2 dashboards pre-provisionados en [`docker/observability/`](../docker/observability/) (*HTTP Metrics Overview* y *Trace & Log Explorer*).
  - Cierre en SonarCloud con **Quality Gate OK**, **0 issues** y **93.8%** de cobertura.

### Hito 7B — `06-catalog-ticketing-relay` (Relay de Catalog a RabbitMQ y Proyección — PR #15 y #16)
- **Archivo histórico:** [`openspec/changes/archive/2026-12-12-06-catalog-ticketing-relay/`](../openspec/changes/archive/2026-12-12-06-catalog-ticketing-relay/)
- **Logros:**
  - Formalización del [ADR 014](./adr/014-Contrato%20de%20eventos%20de%20Catalog%20y%20su%20consumo.md) definiendo el contrato de `catalog.event.{published,updated,cancelled}.v1` (incluyendo `description` y `venue_city`) y `catalog.section.capacity_changed.v1`.
  - Relay del outbox de Catalog hacia `ticketera.events` con *publisher confirms* y `mandatory=True`, consumidor idempotente en Ticketing con DLQ, nuevos endpoints `GET /events/{id}/availability` y `GET /orders`, y retiro definitivo del script puente `catalog_to_seed.py`.
  - Cierre en SonarCloud con **Quality Gate OK** y **96.1%** de cobertura.

### Hito 8 — `08-recommendations-service` (Motor de Recomendaciones Semánticas RAG + Perfil — PR #19)
- **Archivo histórico:** [`openspec/changes/archive/2026-12-12-08-recommendations-service/`](../openspec/changes/archive/2026-12-12-08-recommendations-service/)
- **Logros y alineación con clase (RAG y Agentes):**
  - Actualización del [ADR 007](./adr/007-Sistema%20de%20recomendaciones.md) a **rev. 2**, incorporando la matriz comparativa de enfoques (colaborativo vs. RAG vectorial + perfil vs. GraphRAG) y adoptando un pipeline RAG fijo: índice vectorial alimentado por eventos de RabbitMQ (`catalog.event.{published,updated,cancelled}.v1` y `ticketing.order.paid.v1` enriquecido con `user_id` y `event_id`), búsqueda híbrida + perfil de compras, re-ranking con LLM rápido (`gemini-2.5-flash`) y salida estructurada Pydantic (`event_id`, `motivo <= 140`, `afinidad 0..1`).
  - Guardrails de resiliencia y seguridad: filtro anti-alucinación sobre `event_id` recuperados, *Circuit Breaker* con degradación transparente a top-k vectorial (`degraded: true`), caché en Redis (TTL 10 min), modo offline/CI sin credenciales (`LocalHashEmbeddingAdapter` + `NoopLLMReranker`), métricas `llm_ms` / `llm_tokens` en logs/Prometheus y configuración opcional de `GEMINI_API_KEY` vía `.env` local.
  - Integración completa en API Gateway (`GET /recommendations`, `GET/PATCH/DELETE /recommendations/preferences`), ByteTicket Web (caja *"¿Qué tenés ganas de hacer?"*, tarjetas con `motivo`, degradación silenciosa y controles de privacidad/opt-out), Prometheus, Grafana y script de carga de eventos de demo (`scripts/seed_demo_events.py`, luego integrado en `scripts/setup.{sh,bat}` con 40 eventos).
  - Desacople explícito respecto de un eventual asistente conversacional con Deep Agents *(el identificador `10` se asignó posteriormente a `10-search-multicriterio`, quedando el asistente fuera del alcance de Etapa III)*.

### Hito 9 — `07-cache-multicapa` (Caché Look-Aside en Redis con Invalidación Reactiva — PR #20 y #22)
- **Archivo histórico:** [`openspec/changes/archive/2026-12-12-07-cache-multicapa/`](../openspec/changes/archive/2026-12-12-07-cache-multicapa/)
- **Logros:**
  - Implementación de la estrategia de caché multicapa Look-Aside en Redis (`redis-cache`, `allkeys-lru`, ADR 004) en **Catalog** y **Ticketing** con invalidación reactiva por eventos de dominio y degradación transparente ante caída de Redis (`X-Cache: BYPASS`).
  - Cierre en SonarCloud con **Quality Gate OK**, **1 Code Smell** y **98.0%** de cobertura, completando los 4 pilares de la **Etapa II**.

### Relevamiento de Calidad SonarCloud — Cierre de Etapa II
- 👉 [**Reporte de Deuda Técnica SonarCloud — Etapa II (PR #13 → PR #22)**](./tech-debt/E2-Sonar-tech-debt.md)
- **Resumen de evolución E1 → E2:** **5/6 PRs con Quality Gate OK (83.3%)**, `0.0%` de duplicación en código nuevo, **91.9%** de cobertura promedio en PRs de código, **−60% en issues totales** (`80 → 32`), **−76.7% en vulnerabilidades** (`43 → 10`) y **−75.2% en esfuerzo estimado** (`35h 49m → 8h 52m`).

---

## 8. Avance de Etapa III — Escalabilidad, Resiliencia y Cierre

En la Etapa III se adoptó la separación explícita de PR de código + PR de archivo OpenSpec (`E3-docs/archive-*`), abarcando del **PR #24** al **PR #44** entre Julián Gelvez (`10`, `12`, `15`, base de `14`) y Mariano Fleming (`11`, cierre de `14`, `13`, `16` y documentación consolidada).

### Hito 10 — `10-search-multicriterio` (Búsqueda Multicriterio con PostgreSQL FTS — PR #24 y #27)
- **Archivo histórico:** [`openspec/changes/archive/2026-12-13-10-search-multicriterio/`](../openspec/changes/archive/2026-12-13-10-search-multicriterio/)
- **Logros:**
  - Actualización del [ADR 006](./adr/006-Búsqueda%20multicriterio.md) a **rev. 3 (Aceptado)** e incorporación de `GET /events/search` en `Catalog` con PostgreSQL Full-Text Search (`tsvector` ponderado, `spanish` + `unaccent`) y similitud `pg_trgm` tolerante a typos, con índice actualizado en la misma transacción (**lag cero**).
  - Soporte de filtros combinables (`q`, `category`, `city`, `from`, `to`, `min_price_cents`, `max_price_cents`, `organizer`, `participant`, `sort=relevance|date`, paginación) y caché en `redis-cache` con TTL `30 s` invalidada por eventos `published`/`updated`/`cancelled`.
  - Cierre en SonarCloud con **Quality Gate OK**, **`100.0%`** de cobertura y **1 Code Smell**.

### Hito 11 — `15-gateway-connection-pool` (Pool Persistente Keep-Alive en API Gateway — PR #31 y #32)
- **Archivo histórico:** [`openspec/changes/archive/2026-12-13-15-gateway-connection-pool/`](../openspec/changes/archive/2026-12-13-15-gateway-connection-pool/)
- **Logros:**
  - Remediación de cuello de botella detectado bajo carga (issue #30): reemplazo de la creación de un cliente/conexión TCP por request en `HttpxUpstreamProxy` por **un `httpx.AsyncClient` persistente con pool *keep-alive* por upstream** (`GATEWAY_POOL_MAX_CONNECTIONS=200`, `MAX_KEEPALIVE=100`, `KEEPALIVE_EXPIRY_S=4.0`).
  - Cierre en SonarCloud con **Quality Gate OK**, **0 issues** y **`100.0%`** de cobertura.

### Hito 12 — `12-virtual-waiting-room` (Sala de Espera Virtual FIFO y Control de Admisión — PR #28 y #33)
- **Archivo histórico:** [`openspec/changes/archive/2026-12-13-12-virtual-waiting-room/`](../openspec/changes/archive/2026-12-13-12-virtual-waiting-room/)
- **Logros:**
  - Actualización del [ADR 003](./adr/003-Sala%20de%20espera%20virtual%20para%20eventos%20masivos.md) a **rev. 3 (Aceptado)** y creación del 7.º microservicio backend **`waiting-room`** (`:8004`) respaldado por una instancia Redis dedicada **`redis-queue`** (`noeviction` + AOF cada segundo).
  - Implementación de cola FIFO atómica con **scripts Lua** (`_JOIN`, `_POLL`, `_ADMIT`, `_RELEASE`, `_UPSERT`), *heartbeat* de presencia (`60 s`), *rate-limit* de polling (`429 Retry-After`), dosificación `N` admisiones/s (`10`) y tope `K` activos (`100`), política *fail closed* (`503 QUEUE_UNAVAILABLE`) y emisión de `admission_token` `ES256` verificables por `Ticketing` vía JWKS (`X-Admission-Token` en `POST /holds`).
  - Integración con `Catalog` (`requires_queue` propagado por RabbitMQ), liberación reactiva de cupos en `ticketing.order.{paid,failed}.v1`, contrato [`docs/api/waiting-room.openapi.yaml`](./api/waiting-room.openapi.yaml) y prueba E2E `scripts/e2e_waiting_room.sh` (1.000 usuarios simulados).
  - Cierre con **`98.0%`** de cobertura sobre `2,083 LOC`.

### Hito 13 — `11-refunds-saga` (Devoluciones con Aprobación Administrativa, Auditoría y Saga — PR #36)
- **Archivo histórico:** [`openspec/changes/archive/2026-12-13-11-refunds-saga/`](../openspec/changes/archive/2026-12-13-11-refunds-saga/)
- **Logros:**
  - Actualización del [ADR 008](./adr/008-Devoluciones.md) a **Aceptado (rev. 2)**: devoluciones por orden completa (1:1 con `Payments`), `refund_id = uuid4()` por intento con índice único parcial `uq_refund_active_order` (permitiendo re-solicitar tras `REJECTED` o `FAILED`), máquina de estados unívoca (`REQUESTED` → `REFUND_IN_PROGRESS` → `COMPLETED` | `FAILED`, y `REQUESTED` → `REJECTED`), ventana configurable de 48 h previas al `starts_at` proyectado desde Catalog y cancelación masiva de eventos procesada por lotes.
  - Migración Alembic `0008_refunds_workflow_and_audit.py` (`down_revision = "0007"`), `RefundService` + cierre de Saga en `PaymentEventsHandler` (liberación transaccional de inventario, invalidación de caché y `ticketing.order.refunded.v1`), rutas REST `/refunds` con JWT + RBAC, métrica `ticketing_refunds_total` y contrato OpenAPI actualizado.
  - Exposición en API Gateway (5 rutas con RBAC `client`/`admin`), botón **Solicitar devolución** en **Mis tickets**, colección [`bruno/03-refunds/`](../bruno/03-refunds/) y recorrido E2E [`scripts/e2e_refund.sh`](../scripts/e2e_refund.sh). Cierre en SonarCloud con **Quality Gate OK** y **`92.2%`** de cobertura.

### Hito 14 — `14-stress-test-rnf` (Suite de Pruebas de Estrés k6 y Validación de RNFs — PR #37 y #38)
- **Archivo histórico:** [`openspec/changes/archive/2026-12-13-14-stress-test-rnf/`](../openspec/changes/archive/2026-12-13-14-stress-test-rnf/)
- **Trabajo colaborativo:** Julián Gelvez implementó la infraestructura común (scrape Prometheus de `waiting-room`, 3.er tablero Grafana *ByteTicket — Stress test RNF*, `scripts/stress/integrity.sql`, perfil `stress` con `grafana/k6:0.55.0`, `scripts/stress.sh`/`.bat`, `prepare.js` y escenarios `apertura` y `lectura`); Mariano Fleming completó los escenarios `contencion`, `caos` (Redis, Payments y RabbitMQ) y `resistencia` con verificación de ventanas de 5 minutos (`window_check.py`), consolidó las métricas y redactó el informe final.
- **Resultados destacados:** `0` dobles ventas (`1×201`/`99×409` en asiento, `50×201`/`150×409` en zona cap. 50), `0` eventos perdidos tras caída de RabbitMQ, `503 PAYMENTS_UNAVAILABLE` sin consumir `Idempotency-Key`, `POST /holds` `p95 = 13.5 ms` y `0.00 %` 5xx en resistencia, y contraste empírico de caché (`p95 = 23.8 ms` con caché caliente vs. `~3 s` con `redis-cache` detenido).
- **Documentación:** informe completo en [`docs/stress-test/README.md`](./stress-test/README.md), [ADR 012](./adr/012-Requisitos%20no%20funcionales%20cuantificados.md) pasado a **Aceptado (rev. 2)** y Quality Gate OK en PR #37 y #38.

### Hito 15 — `13-web-v2-admin-hardening` (Hardening de Seguridad Web, Lock Distribuido en Redis, Panel `/admin` y SonarCloud — PR #40 y #41)
- **Archivo histórico:** [`openspec/changes/archive/2026-12-13-13-web-v2-admin-hardening/`](../openspec/changes/archive/2026-12-13-13-web-v2-admin-hardening/)
- **Decisión de arquitectura:** Formalización del [ADR 015](./adr/015-Hardening%20de%20seguridad%20y%20panel%20admin%20de%20ByteTicket%20Web.md) (Aceptado): cierre de las cuatro deudas técnicas registradas en `04-web`, separando el rediseño visual/funcional en el change sucesor (`16-web-experience-v2`).
- **Logros:**
  - **CSRF y cabeceras de seguridad:** nuevo `web_app/csrf.py` sin dependencias externas ni bypass en producción, validando en tiempo constante toda mutación (`POST`, `PUT`, `PATCH`, `DELETE`), con rotación en login/logout, `hx-headers` en HTMX y cabeceras `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options` y `Content-Security-Policy: frame-ancestors 'none'`.
  - **Lock distribuido en Redis y Gunicorn multi-worker:** lock Redis (`SET NX EX` + `WATCH/GET/MULTI/DELETE/EXEC` con fallo seguro `503`), habilitando `WEB_WORKERS=2`.
  - **Rol `admin` y Panel `/admin`:** inicio de sesión `admin` en `auth.py`, nuevo blueprint `admin.py` + `admin.html` para aprobar/rechazar devoluciones y actualizar rol/estado de usuarios.
  - **SonarCloud y CI:** retiro de `src/frontend/**` de `sonar.exclusions`, subida dual de `coverage.xml` + `coverage-frontend.xml` y cierre con **Quality Gate OK**, **`94.7%`** de cobertura y **0 issues**.

### Hito 16 — `16-web-experience-v2` (Experiencia ByteTicket Web v2, Integración Full-Stack y `GET /admin/users` — PR #43 y #44)
- **Archivo histórico:** [`openspec/changes/archive/2026-12-13-16-web-experience-v2/`](../openspec/changes/archive/2026-12-13-16-web-experience-v2/)
- **Logros:**
  - **Backend aditivo (`Identity` + `Gateway`):** incorporación de `GET /admin/users` (paginado, filtros `q`, `role` e `ids` CSV hasta 50 UUIDs, exclusivo `admin`, sin `password_hash`) y actualización de [`docs/api/identity.openapi.yaml`](./api/identity.openapi.yaml).
  - **Panel `/admin` amigable:** enriquecimiento de devoluciones con **título del evento** (`GET /events/{id}`) y **correo del solicitante** (`GET /admin/users?ids=...`, resolviendo solicitantes sin límite por cantidad de usuarios en BD), más tabla paginada y buscador de usuarios por email.
  - **Experiencia ByteTicket Web v2:** hoja de estilos propia `web_app/static/styles.css` (estética oscura WCAG AA, navbar fija, *hero* con búsqueda multicriterio FTS, grilla responsiva y mapa de butacas con disponibilidad real vía `GET /events/{id}/availability?include=seats`), `Mis tickets` persistente (`GET /orders`, sin QR) y flujo completo de sala de espera virtual (`/events/<id>/waiting-room` con polling HTMX, `X-Admission-Token` y toggle `requires_queue` para organizadores).
  - **Remediación SonarCloud pre-merge (`36f30bd`):** corrección integral de los 55 hallazgos iniciales (reemplazo de `<a role="button">` por `.btn`, `<output>` / `aria-live`, `prefers-reduced-motion`, contraste opaco WCAG AA y reducción de complejidad/literales), logrando **Quality Gate OK**, **`91.1%`** de cobertura y **0 issues** en PR #43.

### Hito 17 — `17-local-test-reliability` (Pruebas locales confiables y filtros completos — PR #51 y #52)
- **Archivo histórico:** [`openspec/changes/archive/2026-12-14-17-local-test-reliability/`](../openspec/changes/archive/2026-12-14-17-local-test-reliability/)
- **Logros:** el `test-runner` usa `ticketera_test` y bases lógicas de Redis propias (antes la suite borraba los eventos locales y dos pruebas de caché fallaban con el stack levantado); `e2e_refund.sh` y Bruno usan la clave de admin de Compose; los filtros de ciudad y categoría de la Home incluyen todos los eventos publicados.

### Cierre de Calidad y Documentación Consolidada (Etapa III)
- **Relevamiento SonarCloud — Etapa III:** 👉 [**Reporte de Deuda Técnica SonarCloud — Etapa III (PR #24 → PR #44)**](./tech-debt/E3-Sonar-tech-debt.md) — **12/13 PRs con Quality Gate OK (`92.3%`)**, **`96.0%`** de cobertura promedio en PRs de código (incluyendo Frontend desde PR #40), **−81.3% de issues totales vs. Etapa I** (`80 → 32 → 15`), **`0` bugs** y **`0` blockers**.
- **Guías técnicas por servicio y diagramas (`E3-docs/backend-services-docs`):** documentación individual didáctica con diagramas Mermaid para los 7 microservicios backend ([`docs/api/*.md`](./api/README.md) y `src/backend/*/README.md`), actualización de los diagramas SVG globales ([`architecture-byteticket.svg`](./assets/architecture-byteticket.svg) y [`observability-architecture.svg`](./assets/observability-architecture.svg)), nivelación de [`README.md`](../README.md) y unificación de `scripts/setup.{sh,bat}` con carga automática e idempotente de **40 eventos de demo** (`scripts/seed_demo_events.py`, con soporte `--no-seed`).
