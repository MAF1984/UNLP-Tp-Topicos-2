# 📊 Reporte Completo de Calidad y Deuda Técnica por PR (SonarCloud — Etapa III)

![PRs Analizados](https://img.shields.io/badge/PRs_Analizados-13-2563eb?style=for-the-badge&logo=github)
![Quality Gate](https://img.shields.io/badge/Quality_Gate_OK-12%2F13_(92.3%25)-2ea44f?style=for-the-badge&logo=sonarcloud&logoColor=white)
![Issues Totales](https://img.shields.io/badge/Issues_Detectados-15-10b981?style=for-the-badge&logo=sonarcloud&logoColor=white)
![Vulnerabilidades](https://img.shields.io/badge/Vulnerabilities-6-b91c1c?style=for-the-badge)
![Code Smells](https://img.shields.io/badge/Code_Smells-9-d97706?style=for-the-badge)
![Bugs](https://img.shields.io/badge/Bugs-0-2ea44f?style=for-the-badge)
![Esfuerzo Bruto](https://img.shields.io/badge/Esfuerzo_Acumulado-6h_21m-4b5563?style=for-the-badge)

> [!NOTE]
> Este reporte consolida el análisis de **SonarCloud** de todos los Pull Requests de la **Etapa III — Escalabilidad, Resiliencia, Hardening y Experiencia Web v2**, ordenados cronológicamente desde el **PR #24** hasta el **PR #44** (`10-search-multicriterio`, `15-gateway-connection-pool`, `12-virtual-waiting-room`, `11-refunds-saga`, `14-stress-test-rnf`, `13-web-v2-admin-hardening` y `16-web-experience-v2`). Los datos fueron extraídos directamente de la API pública de SonarCloud (`project=MAF1984_UNLP-Tp-Topicos-2`).

---

## 🧭 Leyenda de Grados Sonar y Escala de Severidad

| Grados SonarCloud | Escala de Severidad (Verde → Rojo) | Tipos de Issue |
| :--- | :--- | :--- |
| ![A](https://img.shields.io/badge/Grade-A-2ea44f?style=flat-square) Excelente (0 issues críticos) | ![INFO](https://img.shields.io/badge/INFO-3b82f6?style=flat-square) Informativo / documentación OpenAPI | 🐞 **BUG** — Fallo de confiabilidad |
| ![B](https://img.shields.io/badge/Grade-B-80cc28?style=flat-square) Bueno (al menos 1 Minor) | ![MINOR](https://img.shields.io/badge/MINOR-22c55e?style=flat-square) Impacto bajo / buenas prácticas | 🔒 **VULNERABILITY** — Riesgo de seguridad |
| ![C](https://img.shields.io/badge/Grade-C-f5a623?style=flat-square) Aceptable con alertas (al menos 1 Major) | ![MAJOR](https://img.shields.io/badge/MAJOR-eab308?style=flat-square) Impacto moderado en calidad/seguridad | ☣️ **CODE_SMELL** — Deuda de mantenibilidad |
| ![D](https://img.shields.io/badge/Grade-D-e67e22?style=flat-square) Deficiente (al menos 1 Critical) | ![CRITICAL](https://img.shields.io/badge/CRITICAL-f97316?style=flat-square) Alto impacto / complejidad elevada | 🔥 **HOTSPOT** — Punto sensible a revisar |
| ![E](https://img.shields.io/badge/Grade-E-d4333f?style=flat-square) Crítico (al menos 1 Blocker) | ![BLOCKER](https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square) Riesgo crítico inmediato (secretos / red) | |

---

## 🏆 Comparativa de Evolución Histórica: Etapa I → Etapa II → Etapa III

| Métrica | Etapa I (PR #1 → #8) | Etapa II (PR #13 → #22) | Etapa III (PR #24 → #44) | Variación E1 → E3 |
| :--- | :---: | :---: | :---: | :---: |
| **PRs con Quality Gate OK** | `2 / 7` (`28.6%`) | `5 / 6` (`83.3%`) | **`12 / 13` (`92.3%`)** | 🟢 **+63.7 pp** |
| **Líneas nuevas analizadas** | `12,356 LOC` | `6,861 LOC` | `6,942 LOC` *(incl. Frontend)* | — |
| **Cobertura promedio (PRs de código)** | `89.5%` | `91.9%` | **`96.0%`** *(hasta `100.0%`)* | 🟢 **+6.5 pp** |
| **Duplicación en código nuevo** | `0.9%` | `0.0%` | **`0.1%`** *(`0.0%` en 12/13 PRs)* | 🟢 **−0.8 pp** |
| **Total de Issues** | `80` | `32` | **`15`** | 🟢 **−81.3%** |
| **Bugs** | `1` | `4` | **`0`** | 🟢 **−100.0%** |
| **Vulnerabilidades** | `43` | `10` | **`6`** *(todas en PR #28)* | 🟢 **−86.0%** |
| **Code Smells** | `36` | `18` | **`9`** | 🟢 **−75.0%** |
| **Blockers** | `10` | `4` | **`0`** | 🟢 **−100.0%** |
| **Esfuerzo bruto acumulado** | `35h 49m` | `8h 52m` | **`6h 21m`** *(solo `1h 36m` de deuda técnica)* | 🟢 **−82.3%** |

> [!TIP]
> **Hito de calidad en Etapa III:** a partir del **PR #40** (`13-web-v2-admin-hardening`), se removió `src/frontend/web_app` de las exclusiones de SonarCloud. Tanto el PR #40 (`616 LOC`, `94.7%` cov.) como el PR #43 (`2,212 LOC`, `91.1%` cov., tras remediar los 55 hallazgos iniciales de accesibilidad/contraste WCAG AA antes del merge) cerraron con **0 bugs, 0 vulnerabilidades, 0 code smells y Quality Gate OK**.

---

## 📋 Tablero Consolidado de Etapa III (PR #24 → PR #44)

| PR | Rama / Alcance | QG | Líneas | 🧪 Coverage | 📑 Dupl. | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | Total Issues | ⏱️ Esfuerzo |
| :---: | :--- | :-: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **#24** | [10-search-multicriterio (`GET /events/search` FTS + caché 30 s)](#pr-24-e3-feature10-search-multicriterio) | ✅ | 497 | **`100.0%`** | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (1) | **1** | `20m` |
| **#27** | `E3-docs/archive-10` *(archive OpenSpec)* | ✅ | `N/A` | `N/A` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **#28** | [12-virtual-waiting-room (cola FIFO + control admisión)](#pr-28-e3-feature12-virtual-waiting-room) | ❌ | 2,083 | **`98.0%`** | `0.6%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![C](https://img.shields.io/badge/C-f5a623?style=flat-square) (6) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (6) | **12** | `5h 44m` |
| **#31** | [15-gateway-connection-pool (pool HTTP keep-alive)](#pr-31-e3-fixgateway-httpx-pool) | ✅ | 43 | **`100.0%`** | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **#32** | `E3-docs/archive-15` *(archive OpenSpec)* | ✅ | `N/A` | `N/A` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **#33** | `E3-docs/archive-12` *(archive OpenSpec)* | ✅ | `N/A` | `N/A` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **#36** | [11-refunds-saga (devoluciones + aprobación admin + Saga)](#pr-36-e3-feature11-refunds-saga) | ✅ | 1,465 | **`92.2%`** | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (2) | **2** | `17m` |
| **#37** | [14-stress-test-rnf (suite k6 + integridad SQL + dashboard)](#pr-37-e3-feature14-stress-test-rnf) | ✅ | 26 | `N/A` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **#38** | `E3-docs/archive-14` *(archive OpenSpec)* | ✅ | `N/A` | `N/A` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **#40** | [13-web-v2-admin-hardening (CSRF, lock Redis, `/admin`, Sonar web)](#pr-40-e3-feature13-web-v2-admin-hardening) | ✅ | 616 | **`94.7%`** | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **#41** | `E3-docs/archive-13` *(archive OpenSpec)* | ✅ | `N/A` | `N/A` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **#43** | [16-web-experience-v2 (Web v2, FTS, cola, `Mis tickets`, `/admin/users`)](#pr-43-e3-feature16-web-experience-v2) | ✅ | 2,212 | **`91.1%`** | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **#44** | `E3-docs/archive-16` *(archive OpenSpec)* | ✅ | `N/A` | `N/A` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **Total** | **Acumulado Etapa III (13 PRs)** | **12/13 ✅** | **6,942** | **96.0% prom.** | **0.1%** | **0 Bugs** | **6 Vulns** | **9 Smells** | **15** | **6h 21m** |

---

## 📈 Análisis Estadístico y Gráficos

### 1. Distribución de Issues por Severidad y por Tipo

![Distribución de Issues de Etapa III](./assets/e3-issues-distribution.svg)

### 2. Issues por PR de Código y Estado del Quality Gate

![Issues por PR en Etapa III](./assets/e3-issues-by-pr.svg)

### 3. Cobertura en Código Nuevo y Evolución Histórica (Etapa I → Etapa II → Etapa III)

![Cobertura y evolución E1 a E3](./assets/e3-coverage-and-evolution.svg)

---

## 🔍 Detalle de PRs con Código (Etapa III)

### PR #24 (`E3-feature/10-search-multicriterio`)
- **Métricas:** `497 LOC` · Coverage **`100.0%`** · Duplicación `0.0%` · QG ✅ · **1 issue (`20m`)**

| Severidad | Tipo | Regla | Mensaje | Archivo | Esfuerzo |
| :---: | :---: | :--- | :--- | :--- | :---: |
| ![MAJOR](https://img.shields.io/badge/MAJOR-eab308?style=flat-square) | ☣️ CODE_SMELL | `python:S107` | Function `search_events` has 15 parameters (> 13 authorized). | `src/backend/catalog/catalog_app/infrastructure/api/routes/events.py:95` | `20min` |

---

### PR #28 (`E3-feature/12-virtual-waiting-room`)
- **Métricas:** `2,083 LOC` · Coverage **`98.0%`** · Duplicación `0.6%` · QG ❌ *(Security Rating C)* · **12 issues (`5h 44m`: `59m` smells + `4h 45m` seguridad Docker/CI/AMQP)**

| Severidad | Tipo | Regla | Mensaje | Archivo | Esfuerzo |
| :---: | :---: | :--- | :--- | :--- | :---: |
| ![CRITICAL](https://img.shields.io/badge/CRITICAL-f97316?style=flat-square) | ☣️ CODE_SMELL | `python:S3776` | Cognitive Complexity `34 > 15`. | `src/backend/catalog/catalog_app/application/event_service.py:171` | `24min` |
| ![CRITICAL](https://img.shields.io/badge/CRITICAL-f97316?style=flat-square) | ☣️ CODE_SMELL | `python:S3776` | Cognitive Complexity `25 > 15`. | `src/backend/waiting_room/waiting_room_app/main.py:28` | `15min` |
| ![CRITICAL](https://img.shields.io/badge/CRITICAL-f97316?style=flat-square) | ☣️ CODE_SMELL | `python:S3776` | Cognitive Complexity `18 > 15`. | `src/backend/ticketing/ticketing_app/main.py:51` | `8min` |
| ![CRITICAL](https://img.shields.io/badge/CRITICAL-f97316?style=flat-square) | ☣️ CODE_SMELL | `python:S3776` | Cognitive Complexity `16 > 15`. | `src/backend/ticketing/ticketing_app/infrastructure/adapters/admission_verifier.py:78` | `6min` |
| ![MAJOR](https://img.shields.io/badge/MAJOR-eab308?style=flat-square) | 🔒 VULNERABILITY | `githubactions:S8541` | Omitting `--only-binary :all:` in `pip install`. | `.github/workflows/pr-pipeline.yml:95` | `1h` |
| ![MAJOR](https://img.shields.io/badge/MAJOR-eab308?style=flat-square) | 🔒 VULNERABILITY | `githubactions:S8544` | Installing Python dependencies without locked versions. | `.github/workflows/pr-pipeline.yml:95` | `1h` |
| ![MAJOR](https://img.shields.io/badge/MAJOR-eab308?style=flat-square) | 🔒 VULNERABILITY | `docker:S8541` | Omitting `--only-binary :all:` in `pip install`. | `src/backend/waiting_room/Dockerfile:10` | `1h` |
| ![MAJOR](https://img.shields.io/badge/MAJOR-eab308?style=flat-square) | 🔒 VULNERABILITY | `docker:S8544` | Installing Python dependencies without locked versions. | `src/backend/waiting_room/Dockerfile:10` | `1h` |
| ![MINOR](https://img.shields.io/badge/MINOR-22c55e?style=flat-square) | 🔒 VULNERABILITY | `python:S5332` | Using AMQP protocol (`amqp://`) instead of AMQPS on internal Docker network. | `src/backend/waiting_room/waiting_room_app/infrastructure/config.py:40` | `30min` |
| ![MINOR](https://img.shields.io/badge/MINOR-22c55e?style=flat-square) | 🔒 VULNERABILITY | `docker:S6471` | `python` image runs as `root` by default. | `src/backend/waiting_room/Dockerfile:1` | `15min` |
| ![MINOR](https://img.shields.io/badge/MINOR-22c55e?style=flat-square) | ☣️ CODE_SMELL | `python:S8410` | Use `Annotated` type hints for FastAPI dependency injection. | `src/backend/ticketing/ticketing_app/infrastructure/api/routes/holds.py:29` | `5min` |
| ![MINOR](https://img.shields.io/badge/MINOR-22c55e?style=flat-square) | ☣️ CODE_SMELL | `python:S5713` | Remove redundant exception class in `except` tuple. | `src/backend/waiting_room/waiting_room_app/infrastructure/adapters/redis_store.py:112` | `1min` |

---

### PR #31 (`E3-fix/gateway-httpx-pool`)
- **Métricas:** `43 LOC` · Coverage **`100.0%`** · Duplicación `0.0%` · QG ✅ · **0 issues**

---

### PR #36 (`E3-feature/11-refunds-saga`)
- **Métricas:** `1,465 LOC` · Coverage **`92.2%`** · Duplicación `0.0%` · QG ✅ · **2 issues (`17m`)**

| Severidad | Tipo | Regla | Mensaje | Archivo | Esfuerzo |
| :---: | :---: | :--- | :--- | :--- | :---: |
| ![CRITICAL](https://img.shields.io/badge/CRITICAL-f97316?style=flat-square) | ☣️ CODE_SMELL | `python:S3776` | Cognitive Complexity `21 > 15`. | `src/backend/ticketing/ticketing_app/application/catalog_events_handler.py:97` | `11min` |
| ![CRITICAL](https://img.shields.io/badge/CRITICAL-f97316?style=flat-square) | ☣️ CODE_SMELL | `python:S1192` | Define a constant instead of duplicating literal `"private, no-store"` 3 times. | `src/backend/ticketing/ticketing_app/infrastructure/api/routes/refunds.py:44` | `6min` |

---

### PR #37 (`E3-feature/14-stress-test-rnf`)
- **Métricas:** `26 LOC` · Duplicación `0.0%` · QG ✅ · **0 issues** *(tras corrección previa al merge)*

---

### PR #40 (`E3-feature/13-web-v2-admin-hardening`)
- **Métricas:** `616 LOC` · Coverage **`94.7%`** · Duplicación `0.0%` · QG ✅ · **0 issues** *(incluyó `src/frontend/web_app` en SonarCloud y remediación previa de accesibilidad WCAG en `admin.html`)*

---

### PR #43 (`E3-feature/16-web-experience-v2`)
- **Métricas:** `2,212 LOC` · Coverage **`91.1%`** · Duplicación `0.0%` · QG ✅ · **0 issues** *(los 55 hallazgos iniciales —20 bugs de `<a role="button">`, 24 smells HTML/CSS de contraste y motion, y 3 smells Python— fueron remediados en el commit `36f30bd` antes del merge)*

---

## 🎯 Ejes de Remediación Pendientes (Deuda Residual de Etapa III)

La deuda residual de Etapa III es mínima (**`1h 36m`** de código Python + hardening de infraestructura en PR #28) y se resume en 3 ejes acotados:

1. **Hardening de contenedores y *supply chain* (PR #28 — 6 vulnerabilidades):** adoptar `requirements.lock` con hashes y `--only-binary :all:` + usuario `non-root` en los Dockerfiles de backend (siguiendo el modelo ya aplicado en `src/frontend/Dockerfile` con `requirements.lock`), y habilitar TLS/AMQPS en despliegues productivos.
2. **Reducción de complejidad cognitiva en funciones *factory*/orquestadoras (5 `python:S3776`):** extraer helpers de inicialización en `event_service.py`, `waiting_room_app/main.py`, `ticketing_app/main.py`, `admission_verifier.py` y `catalog_events_handler.py`.
3. **Limpieza menor de firmas y constantes (3 smells):** encapsular los 15 filtros de `search_events` en un objeto de dependencia FastAPI (`Depends`), extraer la constante `CACHE_CONTROL_NO_STORE = "private, no-store"` en `refunds.py`, y adoptar `Annotated` en `holds.py`.
