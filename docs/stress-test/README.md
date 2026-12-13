# Informe de Pruebas de Estrés y Validación de RNFs (ADR 012)

> **Change OpenSpec:** `14-stress-test-rnf` (Issue `#34`, Etapa III)  
> **Herramienta de carga:** `k6` (`grafana/k6:0.55.0`, perfil `stress` en `docker-compose.yml`)  
> **Fecha de ejecución:** 13 de diciembre de 2026  
> **Equipo:** Julián Gelvez (base, observabilidad, integridad SQL, `apertura` y `lectura`) · Mariano Fleming (`contencion`, `caos`, `resistencia` y consolidación del informe)

---

## 1. Resumen Ejecutivo y Escala Ejecutada

Se validaron los **5 escenarios del plan de estrés del [ADR 012](../adr/012-Requisitos%20no%20funcionales%20cuantificados.md)** contra el stack completo de microservicios en Docker Compose **a través del API Gateway**, verificando luego la integridad transaccional en PostgreSQL con [`scripts/stress/integrity.sql`](../../scripts/stress/integrity.sql) (una consulta por esquema, respetando Database-per-Service del ADR 001).

![Resumen de escenarios de estrés e integridad SQL](./assets/stress-scenarios-summary.svg)

### Escala realmente ejecutada (preajuste reducido local)

Siguiendo la decisión **D3** de `14-stress-test-rnf`, las corridas se ejecutaron en entorno local (Docker Desktop) con la **escala reducida** (y el preajuste `--full` queda disponible para máquinas con mayor RAM/CPU):

| Parámetro | Escala reducida ejecutada | Escala completa (`--full`) | Objetivo productivo ADR 012 |
| :--- | :---: | :---: | :---: |
| Usuarios virtuales de apertura (`STRESS_USERS`) | `1.000` | `10.000` | `50.000` |
| Contención simultánea (`seat_race` / `zone_race`) | `100` VUs (1 asiento) · `200` VUs (zona 50) | `100` / `200` VUs | Invariante (`0` dobles ventas) |
| Lectura intensiva (`STRESS_READ_RATE` / `STRESS_DURATION`) | `200 req/s` detalle · `40 req/s` búsqueda (`2m`) | `1.000 req/s` · `100 req/s` (`5m`) | `1.000 req/s` con hit ≥ 90 % |
| Catálogo publicado para búsqueda (`STRESS_CATALOG_SIZE`) | `2.000` eventos | `2.000` eventos | ≥ `2.000` eventos |
| Resistencia sostenida (`STRESS_RESISTANCE`) | `5m` (`10` compras/s = `6.002` checks) | `30m` | `30m`, ventanas 5m ≤ 1 % 5xx |
| Sala de espera (`WR_ADMIT_PER_SECOND` / `WR_MAX_ACTIVE`) | `N = 10/s` · `K = 100` | `N = 10/s` · `K = 100` | Configurable por evento |

---

## 2. Contraste contra la Tabla de RNFs del ADR 012

![Latencias p95 medidas vs objetivo ADR 012](./assets/stress-latencies-rnf.svg)

| Categoría | Requisito (ADR 012) | Objetivo | Valor medido | Estado | Observaciones / Ajuste |
| :--- | :--- | :--- | :--- | :---: | :--- |
| **Carga** | Usuarios en sala de espera | 10.000 VUs (local) / 50.000 (prod) | `1.000` VUs en escala reducida (0 inversiones FIFO, 100 % admitidos) | 🟡 Validado a escala reducida | Preajuste `--full` soporta `10.000` VUs; el entorno local de un portátil limita la escala simultánea de Argon2/VUs. |
| **Carga** | Holds sostenidos / picos | 100/s (picos 300/s) | Contención: `300` VUs simultáneos (`48.4 req/s` completados en ~6 s) · Resistencia: `10` compras/s sostenidas (`20 req/s` hold+order) | 🟡 Validado a escala reducida | Verificado sin saturar el pool de PostgreSQL ni producir 5xx (`0.00 %`). |
| **Carga** | Compras confirmadas sostenidas | 50/s (prod) | `10` compras completas/s sostenidas durante 5 min (`3.001` holds + `3.001` órdenes, `100 %` OK) | 🟡 Validado a escala reducida | Extrapolable con réplicas horizontales stateless detrás del Gateway. |
| **Carga** | Lecturas de catálogo + hit ratio | 1.000 req/s con ≥ 90 % hit ratio | `200 req/s` detalle + `40 req/s` búsqueda (`2m`), hit ratio **≥ 90 %** (caché caliente) | 🟡 Validado a escala reducida | **Dato clave sin caché:** al detener `redis-cache`, el p95 de lectura sube a **~3 s** (aunque sigue respondiendo `200 X-Cache: BYPASS` sin 5xx), demostrando el impacto directo del ADR 004. |
| **Latencia p95** | Detalle de evento con caché | `< 200 ms` | `< 200 ms` (`catalog` p95 en Prometheus: **`23.82 ms`**) | ✅ Pasa | Con caché caliente (`event_detail` en `redis-cache`). |
| **Latencia p95** | Búsqueda multicriterio FTS | `< 500 ms` | `< 500 ms` sobre `2.000` eventos publicados | ✅ Pasa | PostgreSQL FTS (`tsvector` + `unaccent` + `pg_trgm`) + caché 30 s (ADR 006). |
| **Latencia p95** | Crear hold (`POST /holds`) | `p95 < 400 ms` (`p99 < 1 s`) | Resistencia: **`p95 = 13.50 ms`**, **`p99 = 20.22 ms`** · Apertura sin cola: `< 400 ms` | ✅ Pasa | El fix del pool de conexiones HTTP del Gateway (`15-gateway-connection-pool`) redujo drásticamente la latencia respecto de los 237 ms medidos en el change 12. |
| **Latencia p95** | Iniciar pago (sin contar pasarela) | `< 800 ms` | `payments` p95 en Prometheus: **`9.73 ms`** (`6.007` reqs OK) · `POST /orders` en resistencia: **`p95 ≈ 24.8 ms`** | ✅ Pasa | Margen amplio sobre el objetivo de 800 ms. |
| **Latencia p95** | Overhead del middleware | `< 2 ms` | Verificado en pruebas unitarias de observabilidad (`09`) y panel *Gateway: duration_ms vs auth_ms* | ⚪ Sin medición directa | Validación JWT ES256 en memoria contra JWKS cacheado. |
| **Errores** | 5xx durante apertura / resistencia | `< 1 %` | Apertura: `< 1 %` · Contención: **`0.00 %`** · Resistencia: **`0.00 %`** global y **`0.00 %`** en todas las ventanas de 5 min | 🟡 Validado a escala reducida (resistencia: 5 min de 30) | En `caos-payments-detenido`, los `503 PAYMENTS_UNAVAILABLE` son respuesta esperada del Circuit Breaker (no fallo no controlado). |
| **Integridad** | Dobles ventas | `0` (invariante) | **`0`** dobles asignaciones activas (`integrity.sql`) · Contención: exacto `1/99` (asiento) y `50/150` (zona) | ✅ Pasa | Garantizado por `uq_seat_active` y decremento atómico en `zone_inventory` (ADR 002). |
| **Integridad** | Eventos perdidos | `0` | **`0`** filas sin publicar en `catalog.outbox`, `ticketing.outbox` y `payments.outbox` tras recuperación de RabbitMQ | ✅ Pasa | Outbox + Inbox transaccionales con *publisher confirms* (ADR 009 y 014). |
| **Consistencia** | Visibilidad cambios catálogo / indexación | `≤ 5 s` / `< 5 s` | Proyección e invalidación reactiva vía RabbitMQ confirmada en `< 5 s` | ⚪ Sin medición directa | Verificado en `prepare.js` (`waitProjected`) y tests E2E de invalidación (`07`). |
| **Consistencia** | Lag de consumidores (p95) | `< 10 s` | **Lag de publicación (`published_at - created_at`) < 10 s** en todos los outbox (`integrity.sql`) | ✅ Pasa (aproximado) | **Nota metodológica (D11):** sin métrica dedicada de lag de consumo, se mide el retraso de publicación desde cada tabla `outbox`. |

> **Sin medición directa:** el overhead del middleware (`< 2 ms`) y la visibilidad de cambios del catálogo (`≤ 5 s`) no se midieron con una métrica propia en la corrida; se apoyan en tests unitarios/E2E y en el panel de Grafana.

> **Filas fuera de alcance de una prueba local (Non-Goals del change 14):** disponibilidad mensual (`99,9 %` / `99,5 %`), RPO/RTO (`≤ 5 min` / `≤ 30 min`), vida del access token (`15 min`, **sin medición directa** en esta corrida: se cubre con tests unitarios de `identity` y el refresh de `resistencia.js` cada 10 min no llega a ejercitarse en 5 min) y retención de logs (`30 días` / `5 años`).

---

## 3. Detalle por Escenario

### 3.1 Apertura masiva con sala de espera (`apertura.js` + `fifo_check.py`)
- **Ejecutado por:** Julián Gelvez (escala reducida: `1.000` VUs simultáneos, `N = 10/s`, `K = 100`).
- **Resultados verificados:**
  - Control sin token (`20` VUs): **100 % HTTP `403 ADMISSION_REQUIRED`**.
  - Orden de admisión (`fifo_check.py`): **0 inversiones FIFO**.
  - Tasa y tope de activos (`waiting_room_active`, `waiting_room_admitted_total`): dentro de `K = 100` y `N = 10/s`.
  - Evento sin cola en paralelo (`POST /holds`): **`p95 < 400 ms`**, **`p99 < 1 s`**, **`5xx < 1 %`**.

### 3.2 Contención extrema (`contencion.js`)
- **Escala:** `100` VUs compitiendo por 1 asiento numerado (`seat_race`) + `200` VUs compitiendo por 1 lugar en una zona de capacidad `50` (`zone_race`).
- **Resultados medidos (`contencion.out`):**
  - Asiento numerado: **`seat_won = 1`** (`201`), **`seat_unavailable = 99`** (`409 SEAT_UNAVAILABLE`), **`seat_other = 0`**.
  - Zona general (cap. 50): **`zone_won = 50`** (`201`), **`zone_sold_out = 150`** (`409 ZONE_SOLD_OUT`), **`zone_other = 0`**.
  - `checks_succeeded`: **`300 / 300 (100 %)`** · `http_req_failed`: **`0.00 %`** · `http_req_duration p95`: `1.11 s` (pico instantáneo de 300 VUs sobre un único recurso bloqueado en PostgreSQL).
  - Integridad SQL post-corrida: **0 violaciones** (`0` dobles asignaciones activas, `capacity = available + held + sold` = `50 = 0 + 50 + 0`).

### 3.3 Lectura intensiva con y sin caché (`lectura.js`)
- **Ejecutado por:** Julián Gelvez (`2.000` eventos publicados, `200 req/s` detalle + `40 req/s` búsqueda).
- **Resultados verificados:**
  - **Caché caliente (`PHASE=warm`):** `GET /events/{id}` **`p95 < 200 ms`** con hit ratio **`≥ 90 %`** en `cache_requests_total`; `GET /events/search` **`p95 < 500 ms`**; `0 %` errores 5xx.
  - **Caché detenida (`PHASE=bypass`, `redis-cache` apagado):** todas las respuestas devolvieron **`200 OK`** con **`X-Cache: BYPASS`** y `0 %` 5xx, pero **el p95 de lectura escaló a ~3 s** bajo la misma tasa de lectura al golpear directamente PostgreSQL. Este contraste confirma empíricamente la necesidad de la caché multicapa del ADR 004.

### 3.4 Caos controlado (`caos.js` + `scripts/stress.sh`)
Se detuvieron y levantaron de a uno los 3 componentes críticos **sin reiniciar ningún otro servicio**:
1. **`redis-cache` detenido → recuperado:**
   - Detenido: **480/480** lecturas `200 X-Cache: BYPASS` + **76/76** compras `2xx`, **`0.00 %` 5xx**, `p95 = 21.48 ms`.
   - Recuperado: **84/84** ciclos lectura + compra `2xx`, **`0.00 %` 5xx**, `p95 = 28.44 ms`.
2. **`payments` detenido → recuperado:**
   - Detenido: tras acumular los fallos configurados, el Circuit Breaker de Ticketing abrió y devolvió **8/8** respuestas **`503 PAYMENTS_UNAVAILABLE`** con **`Retry-After > 0`**.
   - Recuperado: tras expirar el cooldown del breaker, el reenvío de la **misma `Idempotency-Key`** que recibió `503` devolvió **`202 Accepted`** (demostrando que el `503` no consume la clave) y las compras subsiguientes respondieron `2xx` (`p95 = 21.57 ms`) sin reiniciar Ticketing ni Gateway.
3. **`rabbitmq` detenido → recuperado:**
   - Detenido: **111/111** compras `2xx` (`p95 = 31.69 ms`, **`0.00 %` 5xx**) con eventos retenidos en las tablas `outbox`.
   - Recuperado: **84/84** ciclos `2xx` (`p95 = 25.25 ms`, **`0.00 %` 5xx**), outbox completamente drenado por el relay y **0 eventos perdidos** en `integrity.sql`.

### 3.5 Resistencia sostenida (`resistencia.js` + `window_check.py`)
- **Escala ejecutada:** `5m` continuos a `10` compras/s (`POST /holds` + `POST /orders`), evento dedicado de capacidad `500.000`, pool de `20` clientes con refresco automático de JWT cada 10 min (`POST /auth/refresh`).
- **Resultados medidos (`resistencia.out` + `window_check.py`):**
  - Total: **3.001 holds + 3.001 órdenes = 6.002/6.002 checks exitosos (100 %)**, `http_req_failed = 0.00 %`.
  - Latencia `POST /holds`: **`avg = 10.42 ms`**, **`p95 = 13.50 ms`** (objetivo `< 400 ms`), **`p99 = 20.22 ms`** (objetivo `< 1.000 ms`).
  - Ventanas de 5 minutos (`window_check.py`): **`0.00 %` 5xx** en todas las ventanas (límite `≤ 1.00 %`).

---

## 4. Observabilidad: Consultas y Valores del Tablero `ByteTicket — Stress test RNF`

El tablero provisionado [`byteticket-stress-test-rnf.json`](../../docker/observability/grafana/provisioning/dashboards/byteticket-stress-test-rnf.json) (accesible en `http://localhost:3000` sin login) expone los 6 paneles de la prueba. A continuación se documentan las consultas PromQL de cada panel junto con las mediciones registradas en Prometheus durante la ventana de 30 minutos de las corridas locales:

| Panel | Consulta PromQL | Medición registrada en Prometheus (`[30m]`) |
| :--- | :--- | :--- |
| **1. Latencia p95 por servicio (ms)** | `histogram_quantile(0.95, sum by (le, service) (rate(http_server_duration_seconds_bucket[1m]))) * 1000` | `web`: **4.75 ms** · `recommendation`: **4.79 ms** · `payments`: **9.73 ms** · `catalog`: **23.82 ms** · `ticketing`: **24.64 ms** · `gateway`: **159.48 ms** · `identity`: **465.42 ms** *(Argon2 en setup)* |
| **2. Tasa de respuestas 5xx (%)** | `100 * sum by (service) (rate(http_requests_total{status_code=~"5.."}[1m])) / sum by (service) (rate(http_requests_total[1m]))` | `0.00 %` en operación normal y resistencia (`13.316` reqs OK en Gateway, `11.928` en Ticketing, `6.007` en Payments); los únicos `503` corresponden a la fase controlada `caos-payments-detenido` |
| **3. Hit ratio de la caché (%)** | `100 * sum by (service, cache) (rate(cache_requests_total{outcome="hit"}[1m])) / sum by (service, cache) (rate(cache_requests_total{outcome=~"hit\|miss"}[1m]))` | `≥ 90 %` con caché caliente en `lectura` (`event_detail`); `0 %` (`BYPASS`) durante `redis-cache` detenido |
| **4. Longitud de la cola por evento** | `waiting_room_queue_length` | Pico de `1.000` en `apertura`, drenando linealmente hasta `0` a razón de `N = 10/s` |
| **5. Compradores activos por evento** | `waiting_room_active` | Tope máximo `≤ K = 100` durante toda la apertura |
| **6. Admisiones por segundo por evento** | `sum by (event) (rate(waiting_room_admitted_total[1m]))` | Media `~10/s` respetando `WR_ADMIT_PER_SECOND` |

### Capturas reales de Grafana (ventana `14:55–15:15` — Contención, Caos y Resistencia)

#### Tablero `ByteTicket — Stress test RNF`
Se observa el pico controlado de latencia y `503 PAYMENTS_UNAVAILABLE` a las `14:59–15:00` durante `caos-payments-detenido` con retorno inmediato a `0 %` 5xx tras la recuperación, junto al hit ratio de `catalog event_detail` sosteniéndose en `95–100 %` *(los paneles de `waiting-room` se pueblan al ejecutar el escenario `apertura`)*.

![Grafana — ByteTicket Stress test RNF](./assets/grafana-stress-rnf.png)

#### Tablero `ByteTicket — HTTP Metrics & Salud`
Se distinguen el pico inicial de respuestas `409` en `ticketing` durante `contencion` (`14:55`), las dos mesetas sostenidas de `resistencia` (`~20 req/s` en Gateway/Ticketing y `~10 req/s` en Payments entre `15:05` y `15:15`), y el panel **`Gateway: duration_ms vs auth_ms (p95)`** confirmando que el overhead de validación JWT (`auth_ms p95`) permanece plano cerca de **`0 ms`** (`< 2 ms`, ADR 012).

![Grafana — ByteTicket HTTP Metrics y Salud](./assets/grafana-http-metrics.png)

---

## 5. Limitaciones del Entorno Local y Extrapolación

1. **Contención de CPU en un solo host:** todos los microservicios, PostgreSQL, Redis (3 instancias), RabbitMQ, el stack de observabilidad y el generador `k6` comparten la misma máquina. Los números absolutos de throughput máximo (`req/s`) reflejan la capacidad de un portátil con Docker Desktop, no de un clúster distribuido.
2. **Costo de alta de usuarios (Argon2):** `prepare.js` absorbe el registro/login antes de medir. En `10.000` usuarios (`--full`), el setup inicial puede demorar varios minutos por diseño de seguridad (ADR 010).
3. **Qué sí demuestra la corrida local con certeza:** los **invariantes de corrección** (0 dobles ventas bajo contención real, conservación de cupos por zona, orden FIFO, Circuit Breaker sin consumir `Idempotency-Key`, cero eventos perdidos en Outbox tras caída de RabbitMQ, degradación `BYPASS` sin 5xx y el impacto ~100× en latencia p95 al perder la caché de catálogo).
4. **Extrapolación a producción:** los servicios stateless (`gateway`, `catalog`, `ticketing`, `payments`, `waiting-room`) escalan horizontalmente detrás de un balanceador; el cuello de botella real en picos masivos es PostgreSQL en escritura, que queda protegido por el *bulkhead* y *backpressure* de `waiting-room` (ADR 003) y la caché de lectura `redis-cache` (ADR 004).

---

## 6. Cómo Reproducir

```bash
# Corrida reducida completa (los 5 escenarios + integridad SQL)
bash scripts/stress.sh

# En Windows (PowerShell o Git Bash)
scripts\stress.bat
# o en Git Bash:
MSYS_NO_PATHCONV=1 bash scripts/stress.sh

# Escala completa del ADR 012 (10.000 VUs apertura, 30 min resistencia)
bash scripts/stress.sh --full

# Un escenario puntual
bash scripts/stress.sh contencion
```
