# 📊 Reporte Completo de Calidad y Deuda Técnica por PR (SonarCloud — Etapa I)

![PRs Analizados](https://img.shields.io/badge/PRs_Analizados-7-2563eb?style=for-the-badge&logo=github)
![Issues Totales](https://img.shields.io/badge/Issues_Detectados-80-dc2626?style=for-the-badge&logo=sonarcloud&logoColor=white)
![Vulnerabilidades](https://img.shields.io/badge/Vulnerabilities-43-b91c1c?style=for-the-badge)
![Code Smells](https://img.shields.io/badge/Code_Smells-36-d97706?style=for-the-badge)
![Bugs](https://img.shields.io/badge/Bugs-1-ea580c?style=for-the-badge)
![Esfuerzo Bruto](https://img.shields.io/badge/Esfuerzo_Acumulado-35h_49m-4b5563?style=for-the-badge)

> [!NOTE]
> Este reporte consolida el análisis histórico de **SonarCloud** ordenado cronológicamente desde el **PR #1** hasta el **PR #8**. Dado que varios PRs se analizaron en paralelo antes de unificar fixes transversales (como `pr-pipeline.yml`, `docker-compose.yml` y `Dockerfile`), algunos hallazgos se contabilizan en más de un PR y su remediación real es menor al esfuerzo bruto acumulado.

---

## 🧭 Leyenda de Grados Sonar y Escala de Severidad

| Grados SonarCloud | Escala de Severidad (Verde → Rojo) | Tipos de Issue |
| :--- | :--- | :--- |
| ![A](https://img.shields.io/badge/Grade-A-2ea44f?style=flat-square) Excelente (0 issues críticos) | ![MINOR](https://img.shields.io/badge/MINOR-22c55e?style=flat-square) Impacto bajo / buenas prácticas | 🐞 **BUG** — Fallo de confiabilidad |
| ![B](https://img.shields.io/badge/Grade-B-80cc28?style=flat-square) Bueno (al menos 1 Minor) | ![MAJOR](https://img.shields.io/badge/MAJOR-eab308?style=flat-square) Impacto moderado en calidad/seguridad | 🔒 **VULNERABILITY** — Riesgo de seguridad |
| ![C](https://img.shields.io/badge/Grade-C-f5a623?style=flat-square) Aceptable con alertas (al menos 1 Major) | ![CRITICAL](https://img.shields.io/badge/CRITICAL-f97316?style=flat-square) Alto impacto / complejidad elevada | ☣️ **CODE_SMELL** — Deuda de mantenibilidad |
| ![D](https://img.shields.io/badge/Grade-D-e67e22?style=flat-square) Deficiente (al menos 1 Critical) | ![BLOCKER](https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square) Riesgo crítico inmediato (secretos / red) | 🔥 **HOTSPOT** — Punto sensible a revisar |
| ![E](https://img.shields.io/badge/Grade-E-d4333f?style=flat-square) Crítico (al menos 1 Blocker) | | |

---

## 📋 Tablero Consolidado (PR #1 → PR #8)

| PR | Título | Líneas | 🧪 Coverage | 📑 Dupl. | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | Total Issues | ⏱️ Esfuerzo |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **#1** | [setup inicial del proyecto, prueba de pipeline github actions](#pr-1-setup-inicial-del-proyecto-prueba-de-pipeline-github-actions) | 76 | `N/A` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **#2** | [se agregaron ADRs y se reorganizo la estructura del repositorio](#pr-2-se-agregaron-adrs-y-se-reorganizo-la-estructura-del-repositorio) | 104 | `0.0%` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![C](https://img.shields.io/badge/C-f5a623?style=flat-square) (4) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (1) | **5** | `4h 05m` |
| **#3** | [Iteración Cero: 00-project-bootstrap](#pr-3-iteración-cero-00-project-bootstrap) | 452 | `0.0%` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![E](https://img.shields.io/badge/E-d4333f?style=flat-square) (8) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (1) | **9** | `6h 21m` |
| **#4** | [feat(ticketing,payments): checkout con holds, órdenes, saga de pago y Payments](#pr-4-featticketingpayments-checkout-con-holds-órdenes-saga-de-pago-y-payments-03-ticketing-checkout) | 5,320 | **`89.5%`** | `0.9%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![E](https://img.shields.io/badge/E-d4333f?style=flat-square) (14) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (9) | **23** | `11h 04m` |
| **#5** | [E1 feature/01 auth gateway](#pr-5-e1-feature01-auth-gateway) | 2,681 | `0.0%` | `0.0%` | ![D](https://img.shields.io/badge/D-e67e22?style=flat-square) (1) | ![E](https://img.shields.io/badge/E-d4333f?style=flat-square) (9) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (7) | **17** | `6h 49m` |
| **#6** | [E1 feature/02 catalog events](#pr-6-e1-feature02-catalog-events) | 3,307 | `0.0%` | `0.0%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![E](https://img.shields.io/badge/E-d4333f?style=flat-square) (8) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (18) | **26** | `7h 30m` |
| **#8** | [feat(web): demo web ByteTicket de la Etapa I (04-web)](#pr-8-featweb-demo-web-byteticket-de-la-etapa-i-04-web) | 416 | **`89.5%`** | `0.9%` | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | ![A](https://img.shields.io/badge/A-2ea44f?style=flat-square) (0) | **0** | `0m` |
| **Total** | **Acumulado Etapa I (7 PRs)** | **12,356** | **89.5%*** | **0.9%*** | **1 Bug** | **43 Vulns** | **36 Smells** | **80** | **35h 49m** |

*\*Cobertura y duplicación medidas tras la unificación del reporte de cobertura (`coverage.xml`) a partir del PR #4 y PR #8.*

---

## 📈 Análisis Estadístico y Gráficos

### 1. Distribución de Issues por Severidad y por Tipo

![Distribución de Issues por Severidad y por Tipo](./assets/issues-distribution.svg)

### 2. Evolución de Issues por PR (Desglose por Severidad)

![Evolución de Issues por PR](./assets/issues-by-pr.svg)

### 3. Esfuerzo Estimado de Remediación y Volumen de Código por PR

![Esfuerzo Estimado y Volumen de Código por PR](./assets/effort-and-size-by-pr.svg)

---

## 🔍 Detalle Cronológico por PR

---

### PR #1: setup inicial del proyecto, prueba de pipeline github actions

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `76 LOC` | `N/A` | `0.0%` | ![Reliability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Bugs` | ![Security A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Vulns` | ![Maintainability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Smells` | `0` |

#### Detalle de Issues
> [!TIP]
> *No se introdujeron Code Smells, Bugs ni Vulnerabilidades en este PR. ¡Excelente!* 🎉

---

### PR #2: se agregaron ADRs y se reorganizo la estructura del repositorio

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `104 LOC` | `0.0%` | `0.0%` | ![Reliability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Bugs` | ![Security C](https://img.shields.io/badge/C-f5a623?style=flat-square) `4 Vulns` | ![Maintainability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `1 Smell` | `0` |

#### Detalle de Issues (Deuda Técnica Introducida — 5 issues · `4h 05m`)

<table>
  <thead>
    <tr>
      <th>Severidad</th>
      <th>Tipo</th>
      <th>Mensaje</th>
      <th>Archivo</th>
      <th>Esfuerzo</th>
    </tr>
  </thead>
  <tbody>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Replace this expression; its boolean value is constant.</td>
      <td><code>src/backend/test_dummy.py</code></td>
      <td>5min</td>
    </tr>
  </tbody>
</table>

---

### PR #3: Iteración Cero: 00-project-bootstrap

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `452 LOC` | `0.0%` | `0.0%` | ![Reliability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Bugs` | ![Security E](https://img.shields.io/badge/E-d4333f?style=flat-square) `8 Vulns` | ![Maintainability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `1 Smell` | `0` |

#### Detalle de Issues (Deuda Técnica Introducida — 9 issues · `6h 21m`)

<table>
  <thead>
    <tr>
      <th>Severidad</th>
      <th>Tipo</th>
      <th>Mensaje</th>
      <th>Archivo</th>
      <th>Esfuerzo</th>
    </tr>
  </thead>
  <tbody>
    <tr style="background-color: rgba(220, 38, 38, 0.20);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Avoid binding the application to all network interfaces.</td>
      <td><code>src/backend/gateway/main.py</code></td>
      <td>5min</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>src/backend/gateway/Dockerfile</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>src/backend/gateway/Dockerfile</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>The "python" image runs with "root" as the default user. Make sure it is safe here.</td>
      <td><code>src/backend/gateway/Dockerfile</code></td>
      <td>15min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Remove this redundant Exception class; it derives from another which is already caught.</td>
      <td><code>src/backend/gateway/app/infrastructure/adapters/infrastructure_checker.py</code></td>
      <td>1min</td>
    </tr>
  </tbody>
</table>

---

### PR #4: feat(ticketing,payments): checkout con holds, órdenes, saga de pago y Payments (03-ticketing-checkout)

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `5,320 LOC` | ![Cov](https://img.shields.io/badge/89.5%25-2ea44f?style=flat-square) | `0.9%` | ![Reliability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Bugs` | ![Security E](https://img.shields.io/badge/E-d4333f?style=flat-square) `14 Vulns` | ![Maintainability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `9 Smells` | `0` |

#### Detalle de Issues (Deuda Técnica Introducida — 23 issues · `11h 04m`)

<table>
  <thead>
    <tr>
      <th>Severidad</th>
      <th>Tipo</th>
      <th>Mensaje</th>
      <th>Archivo</th>
      <th>Esfuerzo</th>
    </tr>
  </thead>
  <tbody>
    <tr style="background-color: rgba(220, 38, 38, 0.20);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Make sure this PostgreSQL password gets changed and removed from the code.</td>
      <td><code>docker-compose.yml</code></td>
      <td>30min</td>
    </tr>
    <tr style="background-color: rgba(220, 38, 38, 0.20);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Make sure this PostgreSQL password gets changed and removed from the code.</td>
      <td><code>docker-compose.yml</code></td>
      <td>30min</td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.18);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Refactor this function to reduce its Cognitive Complexity from 16 to the 15 allowed.</td>
      <td><code>src/backend/payments/payments_app/main.py</code></td>
      <td>6min</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>src/backend/payments/Dockerfile</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>src/backend/payments/Dockerfile</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>src/backend/ticketing/Dockerfile</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>src/backend/ticketing/Dockerfile</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Remove this commented out code.</td>
      <td><code>src/backend/ticketing/ticketing_app/infrastructure/adapters/circuit_breaker.py</code></td>
      <td>5min</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Cleanup after this "yield" may be skipped on early exit.</td>
      <td><code>src/backend/ticketing/ticketing_app/main.py</code></td>
      <td>5min</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Fix the syntax of this issue suppression comment.</td>
      <td><code>src/backend/payments/payments_app/application/payment_service.py</code></td>
      <td>1min</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Cleanup after this "yield" may be skipped on early exit.</td>
      <td><code>src/backend/payments/payments_app/main.py</code></td>
      <td>5min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using AMQP protocol is insecure. Use AMQPS instead.</td>
      <td><code>src/backend/payments/payments_app/infrastructure/background.py</code></td>
      <td>30min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using AMQP protocol is insecure. Use AMQPS instead.</td>
      <td><code>src/backend/ticketing/ticketing_app/infrastructure/background.py</code></td>
      <td>30min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>The "python" image runs with "root" as the default user. Make sure it is safe here.</td>
      <td><code>src/backend/payments/Dockerfile</code></td>
      <td>15min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>The "python" image runs with "root" as the default user. Make sure it is safe here.</td>
      <td><code>src/backend/ticketing/Dockerfile</code></td>
      <td>15min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Use "Annotated" type hints for FastAPI dependency injection</td>
      <td><code>src/backend/payments/payments_app/infrastructure/api/routes/payments.py</code></td>
      <td>5min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Use "Annotated" type hints for FastAPI dependency injection</td>
      <td><code>src/backend/ticketing/ticketing_app/infrastructure/api/routes/holds.py</code></td>
      <td>5min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Remove this redundant Exception class; it derives from another which is already caught.</td>
      <td><code>src/backend/payments/payments_app/infrastructure/adapters/infrastructure_checker.py</code></td>
      <td>1min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Remove this redundant Exception class; it derives from another which is already caught.</td>
      <td><code>src/backend/ticketing/ticketing_app/infrastructure/adapters/infrastructure_checker.py</code></td>
      <td>1min</td>
    </tr>
  </tbody>
</table>

---

### PR #5: E1 feature/01 auth gateway

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `2,681 LOC` | `0.0%` | `0.0%` | ![Reliability D](https://img.shields.io/badge/D-e67e22?style=flat-square) `1 Bug` | ![Security E](https://img.shields.io/badge/E-d4333f?style=flat-square) `9 Vulns` | ![Maintainability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `7 Smells` | `0` |

#### Detalle de Issues (Deuda Técnica Introducida — 17 issues · `6h 49m`)

<table>
  <thead>
    <tr>
      <th>Severidad</th>
      <th>Tipo</th>
      <th>Mensaje</th>
      <th>Archivo</th>
      <th>Esfuerzo</th>
    </tr>
  </thead>
  <tbody>
    <tr style="background-color: rgba(220, 38, 38, 0.20);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Make sure this PostgreSQL password gets changed and removed from the code.</td>
      <td><code>src/backend/identity/identity_app/infrastructure/db/session.py</code></td>
      <td>30min</td>
    </tr>
    <tr style="background-color: rgba(220, 38, 38, 0.20);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Make sure this PostgreSQL password gets changed and removed from the code.</td>
      <td><code>docker-compose.yml</code></td>
      <td>30min</td>
    </tr>
    <tr style="background-color: rgba(220, 38, 38, 0.20);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Make sure this PostgreSQL password gets changed and removed from the code.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>30min</td>
    </tr>
    <tr style="background-color: rgba(220, 38, 38, 0.20);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Avoid binding the application to all network interfaces.</td>
      <td><code>src/backend/gateway/gateway_app/main.py</code></td>
      <td>5min</td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.18);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>🐞 BUG</td>
      <td>Don't use assert inside a try-except that catches AssertionError.</td>
      <td><code>src/backend/gateway/gateway_app/infrastructure/api/middleware.py</code></td>
      <td>5min</td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.18);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Refactor this function to reduce its Cognitive Complexity from 29 to the 15 allowed.</td>
      <td><code>src/backend/gateway/gateway_app/infrastructure/api/middleware.py</code></td>
      <td>19min</td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.18);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Define a constant instead of duplicating this literal "Credenciales inválidas." 3 times.</td>
      <td><code>src/backend/identity/identity_app/application/auth_service.py</code></td>
      <td>6min</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>src/backend/identity/Dockerfile</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>src/backend/identity/Dockerfile</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Simplify this regular expression to reduce its runtime, as it has super-linear performance due to backtracking.</td>
      <td><code>src/backend/identity/identity_app/application/auth_service.py</code></td>
      <td>20min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>The "python" image runs with "root" as the default user. Make sure it is safe here.</td>
      <td><code>src/backend/identity/Dockerfile</code></td>
      <td>15min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Use concise character class syntax '\w' instead of '[A-Za-z0-9_]'.</td>
      <td><code>src/backend/gateway/gateway_app/domain/route_policy.py</code></td>
      <td>5min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Use "list.extend()" instead of consecutive "append()" calls.</td>
      <td><code>src/backend/gateway/gateway_app/infrastructure/api/middleware.py</code></td>
      <td>2min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Remove this redundant Exception class; it derives from another which is already caught.</td>
      <td><code>src/backend/gateway/gateway_app/infrastructure/adapters/infrastructure_checker.py</code></td>
      <td>1min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Remove this redundant Exception class; it derives from another which is already caught.</td>
      <td><code>src/backend/gateway/gateway_app/infrastructure/adapters/infrastructure_checker.py</code></td>
      <td>1min</td>
    </tr>
  </tbody>
</table>

---

### PR #6: E1 feature/02 catalog events

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `3,307 LOC` | `0.0%` | `0.0%` | ![Reliability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Bugs` | ![Security E](https://img.shields.io/badge/E-d4333f?style=flat-square) `8 Vulns` | ![Maintainability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `18 Smells` | `0` |

#### Detalle de Issues (Deuda Técnica Introducida — 26 issues · `7h 30m`)

<table>
  <thead>
    <tr>
      <th>Severidad</th>
      <th>Tipo</th>
      <th>Mensaje</th>
      <th>Archivo</th>
      <th>Esfuerzo</th>
    </tr>
  </thead>
  <tbody>
    <tr style="background-color: rgba(220, 38, 38, 0.20);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Make sure this PostgreSQL password gets changed and removed from the code.</td>
      <td><code>src/backend/catalog/catalog_app/infrastructure/db/session.py</code></td>
      <td>30min</td>
    </tr>
    <tr style="background-color: rgba(220, 38, 38, 0.20);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Make sure this PostgreSQL password gets changed and removed from the code.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>30min</td>
    </tr>
    <tr style="background-color: rgba(220, 38, 38, 0.20);">
      <td><img src="https://img.shields.io/badge/BLOCKER-dc2626?style=flat-square" alt="BLOCKER"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Make sure this PostgreSQL password gets changed and removed from the code.</td>
      <td><code>docker-compose.yml</code></td>
      <td>30min</td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.18);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Refactor this function to reduce its Cognitive Complexity from 33 to the 15 allowed.</td>
      <td><code>src/backend/catalog/catalog_app/application/inventory_service.py</code></td>
      <td>23min</td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.18);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Refactor this function to reduce its Cognitive Complexity from 30 to the 15 allowed.</td>
      <td><code>src/backend/catalog/catalog_app/application/event_service.py</code></td>
      <td>20min</td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.18);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Define a constant instead of duplicating this literal "Evento no encontrado." 5 times.</td>
      <td><code>src/backend/catalog/catalog_app/application/inventory_service.py</code></td>
      <td>10min</td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.18);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Refactor this function to reduce its Cognitive Complexity from 19 to the 15 allowed.</td>
      <td><code>src/backend/catalog/catalog_app/application/inventory_service.py</code></td>
      <td>9min</td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.18);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Define a constant instead of duplicating this literal "Evento no encontrado." 4 times.</td>
      <td><code>src/backend/catalog/catalog_app/application/event_service.py</code></td>
      <td>8min</td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.18);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Refactor this function to reduce its Cognitive Complexity from 17 to the 15 allowed.</td>
      <td><code>src/backend/catalog/catalog_app/application/inventory_service.py</code></td>
      <td>7min</td>
    </tr>
    <tr style="background-color: rgba(249, 115, 22, 0.18);">
      <td><img src="https://img.shields.io/badge/CRITICAL-f97316?style=flat-square" alt="CRITICAL"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Define a constant instead of duplicating this literal "Sección no encontrada." 3 times.</td>
      <td><code>src/backend/catalog/catalog_app/application/inventory_service.py</code></td>
      <td>6min</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>.github/workflows/pr-pipeline.yml</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>src/backend/catalog/Dockerfile</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>src/backend/catalog/Dockerfile</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>The "python" image runs with "root" as the default user. Make sure it is safe here.</td>
      <td><code>src/backend/catalog/Dockerfile</code></td>
      <td>15min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>☣️ CODE_SMELL</td>
      <td>Remove this redundant "response_model" parameter; it duplicates the return type annotation. <em>(x11 ocurrencias)</em></td>
      <td><code>src/backend/catalog/catalog_app/infrastructure/api/routes/events.py</code></td>
      <td>22min <em>(2min c/u)</em></td>
    </tr>
  </tbody>
</table>

---

### PR #8: feat(web): demo web ByteTicket de la Etapa I (04-web)

#### Resumen de Métricas
| 📏 Size | 🧪 Coverage | 📑 Duplications | 🐞 Reliability | 🔒 Security | ☣️ Maintainability | 🔥 Hotspots |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `416 LOC` | ![Cov](https://img.shields.io/badge/89.5%25-2ea44f?style=flat-square) | `0.9%` | ![Reliability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Bugs` | ![Security A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Vulns` | ![Maintainability A](https://img.shields.io/badge/A-2ea44f?style=flat-square) `0 Smells` | `0` |

#### Detalle de Issues
> [!TIP]
> *No se introdujeron Code Smells, Bugs ni Vulnerabilidades en este PR. ¡Excelente!* 🎉

---

### PR #15: feat: relay de Catalog a RabbitMQ y proyección en Ticketing (06-catalog-ticketing-relay)

#### Resumen
El Quality Gate falló por una sola condición: **Security Rating en código nuevo = B** (se exige A). Cobertura, duplicación y hotspots (0) cumplen. La causa es un único issue `python:S5332`, el mismo que ya figura para Ticketing y Payments (PR #4): el relay de Catalog construye la URL del broker con `amqp://` en lugar de `amqps://`.

#### Detalle de Issues (Deuda Técnica Aceptada — 1 issue · `30min`)

<table>
  <thead>
    <tr>
      <th>Severidad</th>
      <th>Tipo</th>
      <th>Mensaje</th>
      <th>Archivo</th>
      <th>Esfuerzo</th>
    </tr>
  </thead>
  <tbody>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td>Using AMQP protocol is insecure. Use AMQPS instead.</td>
      <td><code>src/backend/catalog/catalog_app/infrastructure/background.py</code></td>
      <td>30min</td>
    </tr>
  </tbody>
</table>

> [!NOTE]
> **Decisión:** se acepta como deuda, igual que en `ticketing_app/infrastructure/background.py` y `payments_app/infrastructure/background.py`. RabbitMQ corre solo dentro de la red interna de Docker Compose con credenciales de desarrollo. La corrección real (TLS en RabbitMQ y `amqps://` en los tres servicios) se hará en un change futuro que los cubra a todos; no se resuelve en este PR para no dejar a Catalog distinto de los demás.

---

### PR #28: feat(waiting-room): sala de espera virtual FIFO con tokens de admisión (12-virtual-waiting-room)

#### Resumen
El Quality Gate falló por una sola condición: **Security Rating en código nuevo = C** (se exige A). Cobertura (98 %), duplicación (0,6 %), confiabilidad, mantenibilidad y hotspots (0) cumplen. La causa son **6 vulnerabilidades** en los archivos nuevos del servicio `waiting-room` y de su línea en el pipeline; las cuatro `MAJOR` son las que bajan el rating a C. Ninguna es un defecto del código de negocio: son los mismos hallazgos de hardening de builds y de broker sin TLS que ya figuran para los demás servicios (hallazgos transversales 5 y 6), y Sonar los marca ahora porque el servicio y su línea del pipeline son código nuevo.

#### Detalle de Issues (Deuda Técnica Aceptada — 6 issues · `4h 45m`)

<table>
  <thead>
    <tr>
      <th>Severidad</th>
      <th>Tipo</th>
      <th>Mensaje</th>
      <th>Archivo</th>
      <th>Esfuerzo</th>
    </tr>
  </thead>
  <tbody>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>githubactions:S8541</code> Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>.github/workflows/pr-pipeline.yml:95</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>githubactions:S8544</code> Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>.github/workflows/pr-pipeline.yml:95</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>docker:S8541</code> Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here.</td>
      <td><code>src/backend/waiting_room/Dockerfile:10</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(234, 179, 8, 0.16);">
      <td><img src="https://img.shields.io/badge/MAJOR-eab308?style=flat-square" alt="MAJOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>docker:S8544</code> Using dependencies without locking resolved versions is security-sensitive.</td>
      <td><code>src/backend/waiting_room/Dockerfile:10</code></td>
      <td>1h</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>docker:S6471</code> The "python" image runs with "root" as the default user. Make sure it is safe here.</td>
      <td><code>src/backend/waiting_room/Dockerfile:1</code></td>
      <td>15min</td>
    </tr>
    <tr style="background-color: rgba(34, 197, 94, 0.14);">
      <td><img src="https://img.shields.io/badge/MINOR-22c55e?style=flat-square" alt="MINOR"/></td>
      <td>🔒 VULNERABILITY</td>
      <td><code>python:S5332</code> Using AMQP protocol is insecure. Use AMQPS instead.</td>
      <td><code>src/backend/waiting_room/waiting_room_app/infrastructure/config.py:40</code></td>
      <td>30min</td>
    </tr>
  </tbody>
</table>

> [!NOTE]
> **Decisión:** se aceptan como deuda, con el mismo criterio que en los otros servicios, y no se corrigen en este PR para no dejar a `waiting-room` distinto de los demás.
> - **`python:S5332` (`amqp://`):** RabbitMQ corre solo dentro de la red interna de Docker Compose con credenciales de desarrollo; es la misma deuda aceptada de Ticketing, Payments y Catalog (PR #4 y PR #15).
> - **`S8541` / `S8544` (pip sin `--only-binary` ni versiones bloqueadas):** el `Dockerfile` y la línea del pipeline repiten el patrón de los otros 6 servicios y del frontend, que instalan en el `Dockerfile` con `pip install -r requirements.txt` sin lock. El `requirements.lock` con hashes del frontend se usa solo en el pipeline y en el test-runner.
> - **`docker:S6471` (contenedor como `root`):** ningún `Dockerfile` de los servicios define `USER`.
>
> **Pendiente (change transversal):** agregar un `USER` no-root y pasar los `requirements` a archivos de lock con hashes (`--only-binary :all: --require-hashes`) **en los 7 servicios a la vez** (Gateway, Identity, Catalog, Ticketing, Payments, Recommendation y Waiting Room), junto con sus `Dockerfile` y el pipeline. La corrección de `amqps://` sigue en el change de TLS de RabbitMQ para todos los servicios. Las 6 vulnerabilidades se marcan como *Accepted* en SonarCloud (Mariano).

---

## 🎯 Hallazgos Transversales Clave (Para Plan de Remediación)

1. **🔴 Secretos Hardcodeados (`BLOCKER`):** Credenciales por defecto de PostgreSQL en `docker-compose.yml`, `.github/workflows/pr-pipeline.yml`, `catalog_app/infrastructure/db/session.py` e `identity_app/infrastructure/db/session.py`.
2. **🔴 Binding a todas las interfaces (`BLOCKER`):** `0.0.0.0` detectado en `gateway_app/main.py` (configurar mediante variable de entorno `HOST`).
3. **🟠 Bug de Confiabilidad (`CRITICAL`):** Uso de `assert` dentro de un bloque `try/except AssertionError` en `gateway_app/infrastructure/api/middleware.py`.
4. **🟠 Complejidad Cognitiva (`CRITICAL`):** Funciones por encima del umbral de 15 en `inventory_service.py` (33, 19, 17), `event_service.py` (30), `middleware.py` (29) y `payments_app/main.py` (16).
5. **🟡 Hardening de Builds y Docker (`MAJOR` / `MINOR`):** Uso de `pip` sin lock de versiones ni `--only-binary :all:` en workflows y Dockerfiles, además de ejecución como usuario `root` en contenedores Python. Se repite en `waiting_room` (PR #28); se corregirá en los 7 servicios a la vez, con `requirements` bloqueados con hashes y `USER` no-root.
6. **🟡 Broker sin TLS (`MINOR`, `python:S5332`):** `amqp://` en `background.py` de `ticketing_app`, `payments_app` y `catalog_app` (este último desde el PR #15) y `waiting_room_app/infrastructure/config.py` (desde el PR #28). Corrección: TLS en RabbitMQ y `amqps://` en todos los servicios, en un único change.
