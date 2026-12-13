# 📊 Reporte Completo de Calidad y Deuda Técnica por PR (SonarCloud — Etapa II)

![PRs Analizados](https://img.shields.io/badge/PRs_Analizados-6-2563eb?style=for-the-badge&logo=github)
![Quality Gate](https://img.shields.io/badge/Quality_Gate_OK-5%2F6_(83.3%25)-2ea44f?style=for-the-badge&logo=sonarcloud&logoColor=white)
![Issues Totales](https://img.shields.io/badge/Issues_Detectados-32-eab308?style=for-the-badge&logo=sonarcloud&logoColor=white)
![Vulnerabilidades](https://img.shields.io/badge/Vulnerabilities-10-b91c1c?style=for-the-badge)
![Code Smells](https://img.shields.io/badge/Code_Smells-18-d97706?style=for-the-badge)
![Bugs](https://img.shields.io/badge/Bugs-4-ea580c?style=for-the-badge)
![Esfuerzo Bruto](https://img.shields.io/badge/Esfuerzo_Acumulado-8h_52m-4b5563?style=for-the-badge)

> [!NOTE]
> Este reporte consolida el análisis de **SonarCloud** de todos los Pull Requests de la **Etapa II — Observabilidad, Caché e Inteligencia**, ordenados cronológicamente desde el **PR #13** hasta el **PR #22** (`09-observability-logs-dashboard`, `06-catalog-ticketing-relay`, `08-recommendations-service` y `07-cache-multicapa`). Los datos fueron extraídos directamente de la API pública de SonarCloud (`project=MAF1984_UNLP-Tp-Topicos-2`).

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

## 🏆 Comparativa de Evolución: Etapa I vs. Etapa II

| Métrica | Etapa I (PR #1 → #8) | Etapa II (PR #13 → #22) | Variación |
| :--- | :---: | :---: | :---: |
| **PRs con Quality Gate OK** | `2 / 7` (`28.6%`) | **`5 / 6` (`83.3%`)** | 🟢 **+54.7 pp** |
| **Líneas nuevas analizadas** | `12,356 LOC` | `6,861 LOC` | — |
| **Cobertura promedio (PRs de código)** | `89.5%` *(unificada)* | **`91.9%`** *(hasta `98.0%`)* | 🟢 **+2.4 pp** |
| **Duplicación en código nuevo** | `0.9%` | **`0.0%`** *(en todos los PRs)* | 🟢 **−0.9 pp** |
| **Total de Issues** | `80` | **`32`** | 🟢 **−60.0%** |
| **Vulnerabilidades** | `43` | **`10`** | 🟢 **−76.7%** |
| **Code Smells** | `36` | **`18`** | 🟢 **−50.0%** |
| **Bugs** | `1` | `4` *(todos float `== 0.0` en `reco`)* | 🟡 **+3** *(fácil fix)* |
| **Esfuerzo estimado acumulado** | `35h 49m` | **`8h 52m`** | 🟢 **−75.2%** |

---

## 📋 Tablero Consolidado de Etapa II (PR #13 → PR #22)

| PR | Título | QG | Líneas | 🧪 Coverage | 📑 Dupl. | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | Total Issues | ⏱️ Esfuerzo |
| :---: | :--- | :-: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **#13** | [feat(observability): stack Grafana+Loki+Alloy+Prometheus, traceparent W3C y métricas HTTP (09)](#pr-13-featobservability-stack-grafanalokialloyprometheus-traceparent-w3c-y-métricas-http-09-observability-logs-dashboard) | ✅ | 1,003 | **`93.8%`** | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **#15** | [feat: relay de Catalog a RabbitMQ y proyección en Ticketing (06)](#pr-15-feat-relay-de-catalog-a-rabbitmq-y-proyección-en-ticketing-06-catalog-ticketing-relay) | ✅ | 1,289 | **`96.1%`** | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (4) | **4** | `38m` |
| **#16** | [docs(openspec): archivar 06-catalog-ticketing-relay y sincronizar specs](#pr-16-docsopenspec-archivar-06-catalog-ticketing-relay-y-sincronizar-specs) | ✅ | `N/A` | `N/A` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **#19** | [feat(recommendation): microservicio RAG + perfil + integración Gateway/Web (08)](#pr-19-featrecommendation-microservicio-de-recomendaciones-semánticas-rag--perfil--integración-gatewayweb-08-recommendations-service) | ❌ | 2,594 | `79.7%` | `0.0%` | ![C](https://img.shields.io/badge/C-f5a623?style=flat-square) (4) | ![E](https://img.shields.io/badge/E-d4333f?style=flat-square) (10) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (13) | **27** | `8h 07m` |
| **#20** | [feat(cache): caché multicapa look-aside en Catalog y Ticketing (07)](#pr-20-featcache-caché-multicapa-look-aside-en-catalog-y-ticketing-07-cache-multicapa) | ✅ | 1,975 | **`98.0%`** | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (1) | **1** | `7m` |
| **#22** | [docs(openspec): archivar 07-cache-multicapa y sincronizar specs](#pr-22-docsopenspec-archivar-07-cache-multicapa-y-sincronizar-specs) | ✅ | `N/A` | `N/A` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **Total** | **Acumulado Etapa II (6 PRs)** | **5/6 ✅** | **6,861** | **91.9% prom.** | **0.0%** | **4 Bugs** | **10 Vulns** | **18 Smells** | **32** | **8h 52m** |

> *Nota de contexto:* El **PR #10** (`E1-fix/tech-debt-remediation`) y **PR #11** (`release/E1`) correspondieron al cierre de Etapa I, y el **PR #24** (`E3-feature/10-search-multicriterio`, QG ✅ con 1 Code Smell) inicia la Etapa III y se analizará en el relevamiento de dicha etapa.

---

## 📈 Análisis Estadístico y Gráficos

### 1. Distribución de Issues por Severidad y por Tipo

![Distribución de Issues de Etapa II](./assets/e2-issues-distribution.svg)

### 2. Evolución de Issues por PR (Desglose por Severidad)

![Evolución de Issues por PR en Etapa II](./assets/e2-issues-by-pr.svg)

### 3. Cobertura en Código Nuevo y Comparativa Etapa I vs. Etapa II

![Cobertura y comparativa Etapa I vs Etapa II](./assets/e2-coverage-and-e1-vs-e2.svg)

---

## 🔍 Detalle Cronológico por PR

---

### PR #13: feat(observability): stack Grafana+Loki+Alloy+Prometheus, traceparent W3C y métricas HTTP (09-observability-logs-dashboard)

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `1,003 LOC` | **`93.8%`** | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Bugs` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Vulns` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Smells` | `0` |

#### Detalle de Issues
> [!TIP]
> *Quality Gate en verde con **0 issues** en 1,003 líneas nuevas y `93.8%` de cobertura.* 🎉

---

### PR #15: feat: relay de Catalog a RabbitMQ y proyección en Ticketing (06-catalog-ticketing-relay)

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `1,289 LOC` | **`96.1%`** | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Bugs` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Vulns` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `4 Smells` | `0` |

#### Detalle de Issues (4 issues · `38m` — Quality Gate ✅)

<table>
  <thead>
    <tr>
      <th>Severidad</th>
      <th>Tipo</th>
      <th>Regla</th>
      <th>Mensaje</th>
      <th>Archivo</th>
      <th>Esfuerzo</th>
    </tr>
  </thead>
  <tbody>
    <tr style="background-color: rgba(249, 115, 22, 0.22);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td><code>python:S3776</code></td>
      <td>Refactor this function to reduce its Cognitive Complexity from 33 to the 15 allowed.</td>
      <td><code>src/backend/catalog/catalog_app/application/event_service.py:168</code></td>
      <td><code>23min</code></td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td><code>python:S9152</code></td>
      <td>Cleanup after this "yield" may be skipped on early exit.</td>
      <td><code>src/backend/catalog/catalog_app/main.py:34</code></td>
      <td><code>5min</code></td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td><code>python:S8410</code></td>
      <td>Use "Annotated" type hints for FastAPI dependency injection.</td>
      <td><code>src/backend/ticketing/ticketing_app/infrastructure/api/routes/orders.py:36</code></td>
      <td><code>5min</code></td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td><code>python:S8410</code></td>
      <td>Use "Annotated" type hints for FastAPI dependency injection.</td>
      <td><code>src/backend/ticketing/ticketing_app/infrastructure/api/routes/orders.py:37</code></td>
      <td><code>5min</code></td>
    </tr>
  </tbody>
</table>

---

### PR #16: docs(openspec): archivar 06-catalog-ticketing-relay y sincronizar specs

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `N/A` *(docs)* | `N/A` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Bugs` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Vulns` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Smells` | `0` |

> [!TIP]
> *PR exclusivo de documentación y archivo OpenSpec. **0 issues**.*

---

### PR #19: feat(recommendation): microservicio de recomendaciones semánticas RAG + perfil + integración Gateway/Web (08-recommendations-service)

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `2,594 LOC` | `79.7%` *(−0.3% de meta)* | `0.0%` | ![C](https://img.shields.io/badge/C-f5a623?style=flat-square) `4 Bugs` | ![E](https://img.shields.io/badge/E-d4333f?style=flat-square) `10 Vulns` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `13 Smells` | `0` |

#### Detalle de Issues (27 issues · `8h 07m` — Quality Gate ❌)

<table>
  <thead>
    <tr>
      <th>Severidad</th>
      <th>Tipo</th>
      <th>Regla</th>
      <th>Mensaje</th>
      <th>Archivo</th>
      <th>Esfuerzo</th>
    </tr>
  </thead>
  <tbody>
    <tr style="background-color: rgba(220, 38, 38, 0.22);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>secrets:S6698</code></td>
      <td>Make sure this PostgreSQL password gets changed and removed from the code.</td>
      <td><code>.github/workflows/pr-pipeline.yml:107</code></td>
      <td><code>30min</code></td>
    </tr>
    <tr style="background-color: rgba(220, 38, 38, 0.22);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>secrets:S6698</code></td>
      <td>Make sure this PostgreSQL password gets changed and removed from the code.</td>
      <td><code>docker-compose.yml:336</code></td>
      <td><code>30min</code></td>
    </tr>
    <tr style="background-color: rgba(220, 38, 38, 0.22);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>secrets:S6698</code></td>
      <td>Make sure this PostgreSQL password gets changed and removed from the code.</td>
      <td><code>docker-compose.yml:426</code></td>
      <td><code>30min</code></td>
    </tr>
    <tr style="background-color: rgba(220, 38, 38, 0.22);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>secrets:S6698</code></td>
      <td>Make sure this PostgreSQL password gets changed and removed from the code.</td>
      <td><code>src/backend/recommendation/recommendation_app/main.py:43</code></td>
      <td><code>30min</code></td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.22);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td><code>python:S1192</code></td>
      <td>Define a constant instead of duplicating this literal "NOW()" 5 times.</td>
      <td><code>src/backend/recommendation/recommendation_app/infrastructure/db/tables.py:14</code></td>
      <td><code>10min</code></td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.22);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td><code>python:S3776</code></td>
      <td>Refactor this function to reduce its Cognitive Complexity from 19 to the 15 allowed.</td>
      <td><code>src/backend/recommendation/recommendation_app/main.py:75</code></td>
      <td><code>9min</code></td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>githubactions:S8541</code></td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts.</td>
      <td><code>.github/workflows/pr-pipeline.yml:74</code></td>
      <td><code>1h</code></td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>githubactions:S8544</code></td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>.github/workflows/pr-pipeline.yml:74</code></td>
      <td><code>1h</code></td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>docker:S8541</code></td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts.</td>
      <td><code>src/backend/recommendation/Dockerfile:10</code></td>
      <td><code>1h</code></td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>docker:S8544</code></td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>src/backend/recommendation/Dockerfile:10</code></td>
      <td><code>1h</code></td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🐞 BUG</td>
      <td><code>python:S1244</code></td>
      <td>Do not perform equality checks with floating point values (×2 en línea 34).</td>
      <td><code>src/backend/recommendation/recommendation_app/domain/scoring.py:34</code></td>
      <td><code>10min</code></td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🐞 BUG</td>
      <td><code>python:S1244</code></td>
      <td>Do not perform equality checks with floating point values.</td>
      <td><code>src/backend/recommendation/recommendation_app/domain/scoring.py:84</code></td>
      <td><code>5min</code></td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🐞 BUG</td>
      <td><code>python:S1244</code></td>
      <td>Do not perform equality checks with floating point values.</td>
      <td><code>src/backend/recommendation/recommendation_app/infrastructure/adapters/embedding_adapter.py:47</code></td>
      <td><code>5min</code></td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td><code>python:S3358</code></td>
      <td>Extract this nested conditional expression into an independent statement.</td>
      <td><code>src/backend/recommendation/recommendation_app/application/recommendation_service.py:172</code></td>
      <td><code>5min</code></td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td><code>python:S3358</code></td>
      <td>Extract this nested conditional expression into an independent statement.</td>
      <td><code>src/backend/recommendation/recommendation_app/infrastructure/api/middlewares/request_logging.py:144</code></td>
      <td><code>5min</code></td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>docker:S6471</code></td>
      <td>The "python" image runs with "root" as the default user.</td>
      <td><code>src/backend/recommendation/Dockerfile:1</code></td>
      <td><code>15min</code></td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>python:S5332</code></td>
      <td>Using AMQP protocol is insecure. Use AMQPS instead *(riesgo aceptado en red Docker interna, igual que Catalog)*.</td>
      <td><code>src/backend/recommendation/recommendation_app/main.py:56</code></td>
      <td><code>30min</code></td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td><code>python:S8409</code></td>
      <td>Remove redundant "response_model" parameter (×3 en <code>preferences.py</code> + ×1 en <code>recommendations.py</code>).</td>
      <td><code>src/backend/recommendation/.../routes/{preferences,recommendations}.py</code></td>
      <td><code>8min</code></td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td><code>python:S8410</code></td>
      <td>Use "Annotated" type hints for FastAPI dependency injection (×2 líneas 51–52).</td>
      <td><code>src/backend/recommendation/.../routes/recommendations.py:51-52</code></td>
      <td><code>10min</code></td>
    </tr>
    <tr style="background-color: rgba(59, 130, 246, 0.14);">
      <td><img src="https://img.shields.io/badge/INFO-3b82f6?style=flat-square" alt="INFO"/></td>
      <td>☣️ CODE_SMELL</td>
      <td><code>python:S8415</code></td>
      <td>Document HTTPException 401 in the "responses" parameter (×3 líneas 30, 34, 37).</td>
      <td><code>src/backend/recommendation/.../routes/preferences.py:30-37</code></td>
      <td><code>15min</code></td>
    </tr>
  </tbody>
</table>

---

### PR #20: feat(cache): caché multicapa look-aside en Catalog y Ticketing (07-cache-multicapa)

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `1,975 LOC` | **`98.0%`** | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Bugs` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Vulns` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `1 Smell` | `0` |

#### Detalle de Issues (1 issue · `7m` — Quality Gate ✅)

<table>
  <thead>
    <tr>
      <th>Severidad</th>
      <th>Tipo</th>
      <th>Regla</th>
      <th>Mensaje</th>
      <th>Archivo</th>
      <th>Esfuerzo</th>
    </tr>
  </thead>
  <tbody>
    <tr style="background-color: rgba(249, 115, 22, 0.22);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td><code>python:S3776</code></td>
      <td>Refactor this function to reduce its Cognitive Complexity from 17 to the 15 allowed.</td>
      <td><code>src/backend/ticketing/ticketing_app/main.py:50</code></td>
      <td><code>7min</code></td>
    </tr>
  </tbody>
</table>

---

### PR #22: docs(openspec): archivar 07-cache-multicapa y sincronizar specs

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `N/A` *(docs)* | `N/A` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Bugs` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Vulns` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Smells` | `0` |

> [!TIP]
> *PR exclusivo de documentación y archivo OpenSpec. **0 issues**.*

---

## 🛠️ Plan Priorizado de Remediación (Hacia Etapa III)

El **84.4% de los issues de toda la Etapa II (27/32)** pertenecen a un único servicio nuevo (`recommendation`, PR #19) y pueden remediarse casi por completo en una rama rápida `E2-fix/sonar-e2-remediation`:

1. **Prioridad 1 — Bugs de precisión float (`python:S1244`, 4 issues · `20m`):**
   - Reemplazar `norm == 0.0` y `total_weight == 0.0` por `math.isclose(..., abs_tol=1e-12)` o `<= 0.0` en `recommendation_app/domain/scoring.py` y `embedding_adapter.py`. Sube Reliability de **C → A**.
2. **Prioridad 2 — Cobertura de `recommendation` (`79.7%` → `≥ 85%`):**
   - Sumar tests unitarios puntuales para `GeminiEmbeddingAdapter`, `GeminiLLMReranker` (con `httpx.MockTransport`), `RedisCacheAdapter` y `JWKSVerifier` para superar cómodamente el umbral del 80% de SonarCloud.
3. **Prioridad 3 — Seguridad (`secrets:S6698`, 4 BLOCKER · `docker:S6471` / `S8541` / `S8544`):**
   - Quitar el fallback de contraseña de desarrollo hardcodeado en `recommendation_app/main.py:43` (exigir `RECO_DATABASE_URL` o construirla desde variables de entorno sin literal).
   - Evaluar en Etapa III el endurecimiento homogéneo de Dockerfiles del backend (usuario no-root + `requirements.lock` con `--only-binary :all:` como ya tiene `src/frontend/`).
   - Mantener `python:S5332` (AMQP en red Docker interna) como riesgo aceptado documentado (mismo criterio que `catalog` en PR #15).
4. **Prioridad 4 — Mantenibilidad y Complejidad Cognitiva (`CRITICAL` y `MAJOR`, ~`1h`):**
   - Extraer constante `SQL_NOW = "NOW()"` en `recommendation_app/infrastructure/db/tables.py` (`S1192`).
   - Refactorizar ternarios anidados (`S3358`) y reducir complejidad cognitiva (`S3776`) en `recommendation_app/main.py` (19 → ≤15), `catalog_app/application/event_service.py` (33 → ≤15) y `ticketing_app/main.py` (17 → ≤15).
   - Usar `try ... finally` alrededor del `yield` en `catalog_app/main.py:34` (`S9152`) y `Annotated` / limpiar `response_model` duplicados en FastAPI (`S8409`, `S8410`).

