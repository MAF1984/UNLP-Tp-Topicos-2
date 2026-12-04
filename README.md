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

---

## 📦 Entregables de la Etapa I

| Entregable | Ubicación en el Repositorio | Descripción |
| :--- | :--- | :--- |
| **Flujo de trabajo y CI** | [`CONTRIBUTE.md`](./CONTRIBUTE.md) | Metodología SDD, ramas protegidas, sistema de carriles (*Lanes*), Conventional Commits, política de IA y pipeline CI/CD. |
| **Bitácora de documentación** | [`docs/bitacora.md`](./docs/bitacora.md) | Registro cronológico completo de decisiones, setup, trazabilidad de ADRs, rondas de desarrollo y evolución de la Etapa I. |
| **Changes archivados (OpenSpec)** | [`openspec/changes/archive/`](./openspec/changes/archive/) | Los 6 *changes* cerrados con `proposal.md`, `design.md`, `tasks.md` y `specs/`: `00-project-bootstrap`, `01-auth-gateway`, `02-catalog-events`, `03-ticketing-checkout`, `04-web` y `05-docker-reproducible`. |
| **Especificaciones vigentes** | [`openspec/specs/`](./openspec/specs/) | 17 capacidades (*capabilities*) consolidadas en sintaxis EARS y escenarios Given-When-Then. |
| **Decisiones de Arquitectura (ADRs)** | [`docs/adr/`](./docs/adr/) | 12 ADRs cubriendo microservicios, prevención de doble venta, cola virtual, caché, observabilidad, búsqueda, recomendación, devoluciones, pagos/saga, auth, inventario y RNFs. |
| **APIs y Contratos OpenAPI** | [`docs/api/`](./docs/api/README.md) · [`bruno/`](./bruno/) | Los 4 contratos OpenAPI centralizados (`identity`, `catalog`, `ticketing`, `payments`) validados en CI + colecciones ejecutables de Bruno y script E2E. |
| **Mockups y Demo Web funcional** | [`docs/mockups/E1-byteticket-mockups.md`](./docs/mockups/E1-byteticket-mockups.md) · [`src/frontend/`](./src/frontend/) | Wireframes, mapa de pantallas/rutas y app BFF **ByteTicket** (Flask 3 + Jinja2 + HTMX + Pico.css) operando contra el Gateway real. |
| **Calidad y Deuda Técnica** | [`docs/tech-debt/E1-Sonar-tech-debt.md`](./docs/tech-debt/E1-Sonar-tech-debt.md) | Relevamiento histórico de SonarCloud (PR #1 a PR #8) con tablero, gráficos SVG y ejes de remediación. |

---

## 🏗️ Arquitectura del Sistema

**ByteTicket** sigue una **Arquitectura de Microservicios con Arquitectura Hexagonal (Puertos y Adaptadores)** estricta (verificada automáticamente con `import-linter`) y aislamiento de datos mediante esquemas lógicos independientes en PostgreSQL (`identity`, `catalog`, `ticketing`, `payments`, `reco`):

```text
  Navegador ──▶ ByteTicket Web BFF (Flask 3 + HTMX, :8080) ──▶ Redis (Sesiones)
                        │
                        ▼  (REST + X-Request-ID)
                 API Gateway (FastAPI, :8000)  ──▶ Bitácora HTTP JSON + RBAC (JWKS)
                   ├──▶ Identity Service   (JWT ES256, Refresh Rotation, Roles)
                   ├──▶ Catalog Service    (Eventos, Secciones Numeradas y Generales)
                   └──▶ Ticketing Service  (Holds con TTL, Locks, Idempotency-Key, Outbox)
                                │
                                ▼  (RabbitMQ — Saga de Pago)
                        Payments Service   (Pasarela mock configurable + Compensación)
```

### Servicios y Puertos Locales
| Servicio | Tecnología | Puerto Host | Responsabilidad |
| :--- | :--- | :---: | :--- |
| `web` (ByteTicket) | Flask 3 · Jinja2 · HTMX | `8080` | BFF y demo web para Cliente y Organizador (cookie opaca `HttpOnly`, sin JWT en navegador) |
| `gateway` | FastAPI | `8000` | Punto único de entrada, validación JWT/JWKS, RBAC, `GET /health` y bitácora HTTP |
| `identity` | FastAPI · SQLAlchemy 2 | interno | Registro, login, emisión de tokens ES256, JWKS y gestión de roles |
| `catalog` | FastAPI · SQLAlchemy 2 | interno | Ciclo de vida de eventos (`DRAFT` → `PUBLISHED` → `CANCELLED`), asientos y zonas |
| `ticketing` | FastAPI · SQLAlchemy 2 | interno | Holds temporales (10 min), órdenes idempotentes, prevención de doble venta y Outbox |
| `payments` | FastAPI · SQLAlchemy 2 | interno | Procesamiento asíncrono de pagos simulados (`MOCK_GATEWAY_BEHAVIOR`) y compensaciones |
| `postgres` / `redis` / `rabbitmq` | Postgres 16 · Redis 7 · RabbitMQ 3 | `5432` / `6379` / `5672` (`15672` UI) | Persistencia por esquemas, sesiones/caché y mensajería de saga |

---

## 🚀 Inicio Rápido (Docker-Only)

**Prerrequisitos:** tener instalado Docker Desktop (o Docker Engine con Compose v2), abierto y en estado *running*; puertos `8080`, `8000`,
`5432`, `6379`, `5672` y `15672` libres; conexión a internet en el primer build (puede tardar varios minutos). No hace falta
instalar Python ni crear un archivo `.env`.

**1.** Clonar el repositorio y entrar en la carpeta.

**2.** Levantar todo:

```bash
bash scripts/setup.sh      # macOS y Linux
```

```bat
rem Windows
scripts\setup.bat
```

El script espera a que los servicios estén sanos. Las migraciones se aplican solas al arrancar.

**3.** Abrir <http://localhost:8080>.

Para borrar todos los datos y empezar de cero: `bash scripts/reset.sh` (`scripts\reset.bat` en Windows). Pide confirmación. Solo borra lo de este proyecto (`byteticket-tp2`): no toca otros contenedores, volúmenes ni redes de Docker.
Para apagar sin borrar datos: `docker compose down`.

Si ya tenías levantada una versión anterior y el arranque avisa que el nombre `/ticketera-…` está en uso, bajala una vez (no borra datos): `docker compose -p unlp-tp-topicos-2 down` (el nombre es el de tu carpeta, en minúsculas).

- **Demo Web ByteTicket:** <http://localhost:8080>
- **API Gateway (Healthcheck):** <http://localhost:8000/health>
- **RabbitMQ Management UI:** <http://localhost:15672>

> Para el guion paso a paso de la demo (crear evento como Organizador, sembrarlo con `catalog_to_seed.py`, comprar como Cliente y probar conflictos `409` o modos de pago `reject`/`timeout`), consultar [`src/frontend/README.md`](./src/frontend/README.md).

---

## 🧪 Tests, Linters y Verificación de Contratos

Para correr **toda la suite localmente en Docker** con un solo comando (linters `ruff` y `lint-imports`, validación de los 4 contratos OpenAPI, suite completa del backend —Gateway, Identity, Catalog, Ticketing, Payments y E2E Python— y suite del frontend ByteTicket), sin instalar Python en el host:

```bash
bash scripts/test.sh       # macOS y Linux
```

```bat
rem Windows
scripts\test.bat
```

El pipeline de CI (`.github/workflows/pr-pipeline.yml`) ejecuta exactamente estas mismas validaciones en cada Pull Request hacia `Development` junto con SonarCloud y la revisión automática de Gemini.

### Comandos individuales y prueba E2E en vivo

```bash
# Tests individuales dentro de contenedores (con el stack levantado)
docker compose exec web pytest -q
docker compose run --rm ticketing pytest tests/ticketing
docker compose run --rm payments pytest tests/payments

# Flujo E2E en vivo contra el stack real (vacía las tablas de negocio de Ticketing y Payments)
bash scripts/e2e_checkout.sh            # macOS, Linux o WSL
MSYS_NO_PATHCONV=1 bash scripts/e2e_checkout.sh   # Git Bash en Windows
```

---

## 🗺️ Roadmap del Proyecto

- ✅ **Etapa I — Core del Negocio:** Microservicios base, Auth/RBAC, Catálogo numerado/general, Checkout con holds/locks/idempotencia, Saga de pagos vía RabbitMQ + Outbox, Bitácora HTTP y Demo Web ByteTicket.
- 🔜 **Etapa II — Caché e Inteligencia:** Estrategia de caché multicapa Look-Aside en Redis con invalidación reactiva (ADR 004), relay de eventos de Catalog a Ticketing y motor de recomendaciones (ADR 007).
- 🔜 **Etapa III — Escalabilidad y Resiliencia:** Sala de espera virtual FIFO (ADR 003), devoluciones con saga (ADR 008), búsqueda multicriterio FTS (ADR 006), frontend definitivo y stress test (ADR 012).
