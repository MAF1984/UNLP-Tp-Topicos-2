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

## 🎓 Información Académica

| Campo | Detalle |
| :--- | :--- |
| **Institución / Carrera** | Maestría y Especialización en Ingeniería de Software — **UNLP** |
| **Curso de Postgrado** | *Tópicos de Ingeniería de Software 2* |
| **Docentes** | Dr. Luis Mariano Bibbó (UNLP) · Dr. Andrés Díaz Pace (ISISTAN) · Dr. Joaquín Bogado (UNLP) |
| **Integrantes** | Mariano Fleming · Julián Gelvez |
| **Etapa Actual** | **Etapa I — Core del Negocio** (Microservicios, Concurrencia/Idempotencia, Saga de Pagos y Demo Web) |

### 👥 Entorno de Trabajo del Equipo y Herramientas de IA

La heterogeneidad de sistemas operativos del equipo (**Windows + macOS**) motivó desde el inicio el enfoque **Docker-Only**, las reglas de finales de línea en `.gitattributes` y los scripts multiplataforma (`.sh` y `.bat`):

| Integrante / Rol | Sistema Operativo y Entorno | Asistente / Modelos de IA |
| :--- | :--- | :--- |
| **Mariano Fleming** | **Windows** · Docker Desktop · PowerShell / Git Bash (`scripts\*.bat`) | **Google Antigravity** (modelos Gemini y Claude) + OpenSpec CLI |
| **Julián Gelvez** | **macOS** · Docker Desktop · Bash / Zsh (`scripts/*.sh`) | **Claude Code** (modelos Claude) + OpenSpec CLI |
| **Revisor Automático (CI)** | **GitHub Actions** (`ubuntu-latest`, `scripts/ci/gemini_pr_review.py`) | **Gemini API (`gemini-2.5-flash`)** sobre *diff* filtrado de `src/` |

---

## 📑 Índice Rápido

- [Entregables de la Etapa I](#-entregables-de-la-etapa-i)
- [Arquitectura del Sistema](#️-arquitectura-del-sistema)
- [Inicio Rápido y Pruebas (Docker-Only)](#-inicio-rápido-y-pruebas-docker-only)
- [Flujo de Trabajo con OpenSpec (SDD)](#-flujo-de-trabajo-con-openspec-spec-driven-development)
- [Flujo de GitHub y Automatización (GitHub Actions)](#-flujo-de-github-y-automatización-github-actions)
- [Políticas de Branches, PRs y Commits](#-políticas-de-branches-prs-y-commits)
- [Bitácora y Relevamiento de Calidad / Deuda Técnica](#-bitácora-y-relevamiento-de-calidad--deuda-técnica)
- [Estructura del Repositorio e Índice Documental](#-estructura-del-repositorio-e-índice-documental)
- [Roadmap del Proyecto](#️-roadmap-del-proyecto)

---

## 📦 Entregables de la Etapa I

| Entregable | Ubicación en el Repositorio | Descripción |
| :--- | :--- | :--- |
| **Flujo de trabajo y CI** | [`CONTRIBUTE.md`](./CONTRIBUTE.md) | Metodología SDD, ramas protegidas, sistema de carriles (*Lanes*), Conventional Commits, política de IA y pipeline CI/CD. |
| **Bitácora de documentación** | [`docs/bitacora.md`](./docs/bitacora.md) | Registro cronológico completo de decisiones, setup, trazabilidad de ADRs, rondas de desarrollo e hitos de la Etapa I. |
| **Changes archivados (OpenSpec)** | [`openspec/changes/archive/`](./openspec/changes/archive/) | Los 6 *changes* cerrados con `proposal.md`, `design.md`, `tasks.md` y `specs/`: `00-project-bootstrap`, `01-auth-gateway`, `02-catalog-events`, `03-ticketing-checkout`, `04-web` y `05-docker-reproducible`. |
| **Especificaciones vigentes** | [`openspec/specs/`](./openspec/specs/) | 17 capacidades (*capabilities*) consolidadas en sintaxis EARS y escenarios Given-When-Then. |
| **Decisiones de Arquitectura (ADRs)** | [`docs/adr/`](./docs/adr/) | 12 ADRs cubriendo microservicios, prevención de doble venta, cola virtual, caché, observabilidad, búsqueda, recomendación, devoluciones, pagos/saga, auth, inventario y RNFs. |
| **APIs y Contratos OpenAPI** | [`docs/api/README.md`](./docs/api/README.md) · [`bruno/`](./bruno/) | Los 4 contratos OpenAPI centralizados (`identity`, `catalog`, `ticketing`, `payments`) validados en CI + colecciones ejecutables de Bruno y script E2E. |
| **Mockups y Demo Web funcional** | [`docs/mockups/E1-byteticket-mockups.md`](./docs/mockups/E1-byteticket-mockups.md) · [`src/frontend/`](./src/frontend/) | Wireframes, mapa de pantallas/rutas y app BFF **ByteTicket** (Flask 3 + Jinja2 + HTMX + Pico.css) operando contra el Gateway real. |
| **Calidad y Deuda Técnica** | [`docs/tech-debt/E1-Sonar-tech-debt.md`](./docs/tech-debt/E1-Sonar-tech-debt.md) | Relevamiento histórico de SonarCloud (PR #1 a PR #8) con tablero, gráficos SVG y ejes de remediación. |

---

## 🏗️ Arquitectura del Sistema

**ByteTicket** implementa una **Arquitectura de Microservicios con Arquitectura Hexagonal (Puertos y Adaptadores)** estricta —verificada automáticamente mediante contratos en `import-linter`— y aislamiento de persistencia **Database-per-Service** con esquemas y roles independientes en PostgreSQL (`identity`, `catalog`, `ticketing`, `payments`, `reco`).

![Arquitectura de Microservicios de ByteTicket](./docs/assets/architecture-byteticket.svg)

### Servicios y Puertos Locales
| Servicio | Tecnología | Puerto Host | Responsabilidad |
| :--- | :--- | :---: | :--- |
| `web` (ByteTicket) | Flask 3 · Jinja2 · HTMX | `8080` | BFF y demo web para Cliente y Organizador (cookie opaca `HttpOnly`, sin JWT en navegador) |
| `gateway` | FastAPI | `8000` | Punto único de entrada, validación JWT ES256/JWKS, RBAC, `GET /health` y bitácora HTTP |
| `identity` | FastAPI · SQLAlchemy 2 | interno (`8001`) | Registro, login, emisión de tokens ES256, JWKS y gestión de roles |
| `catalog` | FastAPI · SQLAlchemy 2 | interno (`8002`) | Ciclo de vida de eventos (`DRAFT` → `PUBLISHED` → `CANCELLED`), asientos y zonas |
| `ticketing` | FastAPI · SQLAlchemy 2 | interno (`8000`) | Holds temporales (10 min), órdenes idempotentes, prevención de doble venta y Outbox |
| `payments` | FastAPI · SQLAlchemy 2 | interno (`8000`) | Procesamiento asíncrono de pagos simulados (`MOCK_GATEWAY_BEHAVIOR`) y compensaciones |
| `db-roles` | PostgreSQL 16 (one-shot) | — | Aplica de forma idempotente los roles aislados por esquema en cada arranque |
| `test-runner` | Python 3.12 (`profile: test`) | — | Runner efímero bajo demanda que espeja el CI (`ruff`, `lint-imports`, OpenAPI y `pytest`) |
| `postgres` / `redis` / `rabbitmq` | Postgres 16 · Redis 7 · RabbitMQ 3 | `5432` / `6379` / `5672` (`15672` UI) | Persistencia por esquemas, sesiones/caché y mensajería de saga |

---

## 🚀 Inicio Rápido y Pruebas (Docker-Only)

**Prerrequisitos:** Docker Desktop (o Docker Engine con Compose v2) abierto y en estado *running*; puertos `8080`, `8000`, `5432`, `6379`, `5672` y `15672` libres; conexión a internet en el primer build. No hace falta instalar Python ni crear un archivo `.env`.

### 1. Levantar todo el ecosistema
```bash
# macOS y Linux
bash scripts/setup.sh      
```
```bat
rem Windows
scripts\setup.bat
```
El script espera a que todos los servicios estén `healthy` y aplica automáticamente las migraciones y roles de base.
- **Demo Web ByteTicket:** <http://localhost:8080>
- **API Gateway (Healthcheck):** <http://localhost:8000/health>
- **RabbitMQ Management UI:** <http://localhost:15672>

> Para borrar volúmenes y empezar de cero (pide confirmación y solo afecta al proyecto `byteticket-tp2`): `bash scripts/reset.sh` / `scripts\reset.bat`. Para apagar sin borrar datos: `docker compose down`. Guion paso a paso de la demo en [`src/frontend/README.md`](./src/frontend/README.md).

### 2. Correr toda la suite de tests y validaciones en Docker
Un único comando ejecuta localmente —sin instalar Python en el host— `ruff`, `lint-imports`, validación de los 4 contratos OpenAPI, toda la suite del backend (Gateway, Identity, Catalog, Ticketing, Payments y E2E Python) y la suite del frontend:

```bash
# macOS y Linux
bash scripts/test.sh       
```
```bat
rem Windows
scripts\test.bat
```

### 3. Prueba E2E en vivo y colecciones Bruno
```bash
# Flujo E2E en vivo contra el stack real (vacía las tablas de negocio de Ticketing y Payments)
# macOS, Linux o WSL
bash scripts/e2e_checkout.sh                      
# Git Bash en Windows
MSYS_NO_PATHCONV=1 bash scripts/e2e_checkout.sh   
```
Para explorar y probar las APIs de forma interactiva también se incluyen colecciones ejecutables en [`bruno/01-auth-gateway/`](./bruno/01-auth-gateway/) y [`bruno/02-catalog-events/`](./bruno/02-catalog-events/).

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

### Changes completados y archivados en Etapa I
| # | Change Archivado | Capacidades Sincronizadas |
| :-: | :--- | :--- |
| 00 | [`2026-11-20-00-project-bootstrap`](./openspec/changes/archive/2026-11-20-00-project-bootstrap/) | `gateway-health` |
| 01 | [`2026-11-23-01-auth-gateway`](./openspec/changes/archive/2026-11-23-01-auth-gateway/) | `identity-auth`, `gateway-rbac`, `gateway-http-logging` |
| 02 | [`2026-11-23-02-catalog-events`](./openspec/changes/archive/2026-11-23-02-catalog-events/) | `catalog-events`, `catalog-inventory` |
| 03 | [`2026-11-23-03-ticketing-checkout`](./openspec/changes/archive/2026-11-23-03-ticketing-checkout/) | `ticketing-holds`, `ticketing-orders-idempotency`, `ticketing-checkout-saga`, `payments-gateway` |
| 04 | [`2026-11-25-04-web`](./openspec/changes/archive/2026-11-25-04-web/) | `web-app-runtime`, `web-event-browsing`, `web-gateway-client`, `web-owner-events`, `web-session-auth`, `web-ticket-purchase` |
| 05 | [`2026-12-04-05-docker-reproducible`](./openspec/changes/archive/2026-12-04-05-docker-reproducible/) | `local-environment` |

---

## ⚙️ Flujo de GitHub y Automatización (GitHub Actions)

Cada Pull Request hacia `Development` o `main` dispara automáticamente el pipeline secuencial definido en [`.github/workflows/pr-pipeline.yml`](./.github/workflows/pr-pipeline.yml). Los jobs están encadenados con `needs:` para ahorrar cómputo y evitar analizar código roto:

```text
  PR abierto / actualizado (no draft) hacia Development o main
        │
        ▼
  ┌──────────────────────────────────────────────────────────────────────┐
  │ 1. Run Tests (Ubuntu + Postgres 16 + Redis 7 + RabbitMQ 3)          │
  │    • ruff check .  &  lint-imports (Arquitectura Hexagonal)          │
  │    • openapi-spec-validator sobre los 4 docs/api/*.openapi.yaml      │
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
- **Política de IA y Mitigación de *Bus Factor*:** los agentes de IA asisten el diseño y la implementación, pero la autoría y responsabilidad son del equipo. Ningún PR se aprueba si el desarrollador no comprende y puede defender el *diff* completo.
- **Estándar de commits ([Conventional Commits](https://www.conventionalcommits.org/)):** `<tipo>(<alcance>): <descripción>` usando `feat`, `fix`, `docs`, `test`, `refactor`, `chore`, `ci`.

---

## 📊 Bitácora y Relevamiento de Calidad / Deuda Técnica

### 📓 Bitácora de Proyecto
- **Documento en el repositorio:** [`docs/bitacora.md`](./docs/bitacora.md)

Documenta el setup de OpenSpec, la configuración de protección de ramas y CI, la tabla de trazabilidad de los **12 ADRs** contra los desafíos del enunciado, la estrategia de trabajo en paralelo en **2 rondas** y la cronología detallada de los 6 hitos de la Etapa I.

### 🛡️ Relevamiento de Calidad y Deuda Técnica (SonarCloud)
- **Informe completo con estadísticas y gráficos SVG:** [`docs/tech-debt/E1-Sonar-tech-debt.md`](./docs/tech-debt/E1-Sonar-tech-debt.md)

Consolida el análisis histórico de SonarCloud ordenado cronológicamente del **PR #1 al PR #8** (12.356 líneas analizadas, cobertura unificada del **89.5%** en backend y **0 issues** en el último PR `04-web`), con tablero de grados Sonar, escala de severidad verde → rojo, gráficos vectoriales ([distribución](./docs/tech-debt/assets/issues-distribution.svg), [evolución por PR](./docs/tech-debt/assets/issues-by-pr.svg), [esfuerzo y LOC](./docs/tech-debt/assets/effort-and-size-by-pr.svg)) y ejes priorizados de remediación hacia la Etapa II.

---

## 📂 Estructura del Repositorio e Índice Documental

```text
UNLP-Tp-Topicos-2/
├── .github/
│   ├── CODEOWNERS
│   └── workflows/pr-pipeline.yml        # CI: Lint + OpenAPI + Pytest + SonarCloud + Gemini PR Review
├── bruno/                               # Colecciones ejecutables HTTP (01-auth-gateway, 02-catalog-events)
├── docker/
│   ├── init-db/                         # 01-init-schemas.sql y 02-service-roles.sql (aislamiento por esquema)
│   └── test-runner.Dockerfile           # Runner efímero de pruebas y linters (--profile test)
├── docs/
│   ├── adr/                             # 12 Architecture Decision Records (001 a 012)
│   ├── api/                             # 4 contratos OpenAPI centralizados + README índice
│   ├── assets/                          # Diagrama vectorial SVG de arquitectura
│   ├── mockups/                         # Wireframes y recorrido visual de ByteTicket (Etapa I)
│   ├── tech-debt/                       # Reporte SonarCloud (PR #1–#8) + gráficos SVG en assets/
│   └── bitacora.md                      # Bitácora consolidada de la Etapa I
├── openspec/
│   ├── config.yaml                      # Contexto del dominio, stack y reglas SDD
│   ├── changes/archive/                 # 6 changes archivados (proposal, specs, design, tasks)
│   └── specs/                           # 17 especificaciones vigentes (EARS + Given-When-Then)
├── scripts/
│   ├── setup.sh / setup.bat             # Arranque reproducible del stack completo
│   ├── test.sh / test.bat               # Ejecución unificada de linters, OpenAPI y todos los tests
│   ├── reset.sh / reset.bat             # Limpieza con confirmación (acotada a byteticket-tp2)
│   ├── e2e_checkout.sh                  # Prueba E2E en vivo de la saga de compra y pagos
│   └── ci/gemini_pr_review.py           # Revisor automático de PRs con Gemini
├── src/
│   ├── backend/
│   │   ├── gateway/                     # API Gateway (RBAC, JWKS, bitácora HTTP, /health)
│   │   ├── identity/                    # Identity Service (JWT ES256, JWKS, refresh rotation)
│   │   ├── catalog/                     # Catalog Service (eventos, secciones numeradas y generales)
│   │   ├── ticketing/                   # Ticketing Service (holds, locks, idempotencia, Outbox)
│   │   ├── payments/                    # Payments Service (pasarela mock, saga compensatoria)
│   │   ├── e2e/                         # Flujo Python ejecutado por e2e_checkout.sh
│   │   └── tests/                       # 84 archivos de tests (unitarios, integración, contrato y E2E)
│   └── frontend/                        # ByteTicket Web BFF (Flask 3 + Jinja2 + HTMX + 13 archivos de tests)
├── CONTRIBUTE.md                        # Guía de contribución, carriles, CI y política de IA
├── docker-compose.yml                   # Orquestación completa del proyecto byteticket-tp2
├── pyproject.toml                       # Configuración de Ruff, Import-Linter y Pytest
└── sonar-project.properties             # Configuración de cobertura y exclusiones de SonarCloud
```

### 📚 Índice Completo de Documentación

| Categoría | Documentos |
| :--- | :--- |
| **Gobernanza y Bitácora** | [`CONTRIBUTE.md`](./CONTRIBUTE.md) · [`docs/bitacora.md`](./docs/bitacora.md) · [`openspec/config.yaml`](./openspec/config.yaml) |
| **Calidad y Deuda Técnica** | [`docs/tech-debt/E1-Sonar-tech-debt.md`](./docs/tech-debt/E1-Sonar-tech-debt.md) · [`sonar-project.properties`](./sonar-project.properties) |
| **Contratos API y Pruebas** | [`docs/api/README.md`](./docs/api/README.md) · [`identity.openapi.yaml`](./docs/api/identity.openapi.yaml) · [`catalog.openapi.yaml`](./docs/api/catalog.openapi.yaml) · [`ticketing.openapi.yaml`](./docs/api/ticketing.openapi.yaml) · [`payments.openapi.yaml`](./docs/api/payments.openapi.yaml) · [`bruno/`](./bruno/) |
| **Mockups y Guías de Servicios** | [`docs/mockups/E1-byteticket-mockups.md`](./docs/mockups/E1-byteticket-mockups.md) · [`src/frontend/README.md`](./src/frontend/README.md) · [`src/backend/gateway/README.md`](./src/backend/gateway/README.md) · [`src/backend/ticketing/README.md`](./src/backend/ticketing/README.md) · [`src/backend/payments/README.md`](./src/backend/payments/README.md) |
| **ADRs — Etapa I (Core)** | [`001 Microservicios`](./docs/adr/001-Arquitectura%20base%20de%20microservicios.md) · [`002 Doble venta`](./docs/adr/002-Prevención%20de%20doble%20venta%20%28idempotencia%20y%20concurrencia%29.md) · [`005 Observabilidad`](./docs/adr/005-Observabilidad,%20bitácora%20de%20solicitudes%20HTTP%20y%20auditoría.md) · [`009 Pagos/Saga/Outbox`](./docs/adr/009-Pagos,%20Saga%20y%20Outbox.md) · [`010 Auth y RBAC`](./docs/adr/010-Autenticación%20y%20autorización.md) · [`011 Inventario`](./docs/adr/011-Modelo%20de%20inventario%20numerado%20y%20no%20numerado.md) |
| **ADRs — Etapas II y III** | [`003 Sala virtual`](./docs/adr/003-Sala%20de%20espera%20virtual%20para%20eventos%20masivos.md) · [`004 Caché multicapa`](./docs/adr/004-Estrategia%20de%20caché%20multicapa.md) · [`006 Búsqueda FTS`](./docs/adr/006-Búsqueda%20multicriterio.md) · [`007 Recomendaciones`](./docs/adr/007-Sistema%20de%20recomendaciones.md) · [`008 Devoluciones`](./docs/adr/008-Devoluciones.md) · [`012 RNFs y Stress`](./docs/adr/012-Requisitos%20no%20funcionales%20cuantificados.md) |

---

## 🗺️ Roadmap del Proyecto

- ✅ **Etapa I — Core del Negocio:** Microservicios base, Auth ES256/RBAC, Catálogo numerado/general, Checkout con holds/locks/idempotencia, Saga de pagos vía RabbitMQ + Outbox, Bitácora HTTP, Demo Web ByteTicket y entorno Docker 100% reproducible.
- 🔜 **Etapa II — Caché e Inteligencia:** Estrategia de caché multicapa Look-Aside en Redis con invalidación reactiva (ADR 004), relay de eventos de Catalog a Ticketing y motor de recomendaciones (ADR 007).
- 🔜 **Etapa III — Escalabilidad y Resiliencia:** Sala de espera virtual FIFO (ADR 003), devoluciones con saga (ADR 008), búsqueda multicriterio FTS (ADR 006), frontend definitivo y stress test (ADR 012).
