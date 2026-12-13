## ADR 013: Stack de agregación de logs, métricas y dashboard de observabilidad

**Estado:** Aceptado · **Fecha:** 12/12/2026 · **Etapa:** II (complementa al ADR 005)

**Drivers:** el ADR 005 definió el formato JSON de bitácora HTTP, la propagación W3C `traceparent` y el uso de histogramas para latencias (descartando parsear logs para métricas), pero dejó abierta la elección concreta del colector, almacenamiento y visualización. En Etapa II necesitamos una consola operativa reproducible en Docker para correlacionar trazas entre microservicios, observar latencias p50/p95/p99 y tasas de error en vivo, y dejar la base lista para el *stress test* de Etapa III (ADR 012).

**Contexto:** actualmente solo el API Gateway emite el esquema JSON completo del ADR 005 y propaga `traceparent` W3C; `web` solo emite `X-Request-ID` con campos reducidos, `ticketing` y `payments` usan `X-Request-ID` como `trace_id` e ignoran `traceparent`, e `identity` y `catalog` emiten logs planos de Uvicorn. Además, el equipo trabaja con Windows y macOS en modo Docker-Only, por lo que el stack de observabilidad debe ser liviano en RAM y levantarse listo para usar con `scripts/setup.{sh,bat}` sin configuración manual.

**Alternativas consideradas:**

- *ELK / OpenSearch (Elasticsearch + Logstash/Filebeat + Kibana):* descartado por alto consumo de RAM (2–4 GB) y tiempo de arranque en entornos locales de docentes/estudiantes.
- *Solo Loki + Grafana (calculando percentiles vía LogQL):* descartado porque contradice el ADR 005 (parsear logs para calcular latencias degrada bajo alta carga en el *stress test* de Etapa III).
- *Dozzle o vista embebida en ByteTicket Web:* descartado; sirve para ver *tail* de logs, pero no provee consultas por `trace_id` indexado ni gráficos de histogramas p50/p95/p99.
- *Grafana + Loki + Grafana Alloy + Prometheus (elegida):* liviana (~420 MB RAM totales), separa limpiamente logs/trazas (Loki) de métricas/histogramas (Prometheus), lee `stdout` de Docker sin acoplar la lógica de negocio y soporta *provisioning* declarativo de datasources y dashboards en Git.

**Decisión:**

1. **Separación de señales (Logs vs. Métricas):**
   - **Logs estructurados → Grafana Alloy → Loki:** cada servicio escribe una línea JSON sanitizada a `stdout` con el esquema unificado del ADR 005 (`timestamp` ISO 8601 UTC, `service`, `request_id`, `trace_id`, `method`, `path`, `route`, `status_code`, `duration_ms`, `outcome`, y `auth_ms`/`user_id`/`role` cuando aplican). **Grafana Alloy** descubre automáticamente los contenedores del proyecto Compose `byteticket-tp2` vía `/var/run/docker.sock` (solo lectura) y envía los logs etiquetados a **Loki** (modo *single-binary* con volumen local `loki_data`).
   - **Métricas HTTP → Prometheus:** cada uno de los 6 servicios (`web`, `gateway`, `identity`, `catalog`, `ticketing`, `payments`) expone un endpoint interno `GET /metrics` (formato Prometheus text, `prometheus-client`, **no** ruteado en el API Gateway hacia el exterior) con:
     - `http_server_duration_seconds` (Histogram con labels `service`, `route`, `method`, `status_class` — tal como especifica ADR 005).
     - `http_requests_total` (Counter con labels `service`, `route`, `method`, `status_code`, `outcome`).
     - `http_auth_duration_seconds` (Histogram en `gateway` con labels `service`, `outcome`).
   - **Prometheus** realiza *scrape* cada 10 s sobre los 6 servicios en la red interna `ticketera-network` y persiste en el volumen `prometheus_data`.
2. **Propagación W3C `traceparent` y `X-Request-ID` end-to-end:**
   - Todos los servicios validan/generan `X-Request-ID` (`^[A-Za-z0-9._-]{1,64}$`) y `traceparent` (`^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$`), extraen el `trace_id` de 32 hex y lo propagan tanto en llamadas HTTP salientes (`web -> gateway -> servicios -> payments`) como en eventos Outbox/RabbitMQ (`ticketing <-> payments`).
   - Cada servicio implementa su middleware localmente (en su capa `infrastructure`) para respetar el aislamiento *share-nothing* de microservicios (ADR 001) y los contratos de `import-linter`.
3. **Visualización y Dashboards-as-Code en Grafana (`:3000`):**
   - Grafana corre en `http://localhost:3000` (configurable vía `GRAFANA_PORT`) con acceso anónimo de solo lectura (`GF_AUTH_ANONYMOUS_ENABLED=true`, `Viewer`) para demostraciones sin fricción; los cambios de configuración siguen requiriendo usuario administrador.
   - Datasources (`Prometheus` y `Loki`) y 2 dashboards JSON se versionan en `docker/observability/grafana/provisioning/`:
     1. **ByteTicket — HTTP Metrics & Salud:** RPS por servicio, latencias p50/p95/p99 (`histogram_quantile` sobre `http_server_duration_seconds`), `duration_ms` vs `auth_ms` en Gateway, tasas de error `2xx`/`4xx`/`409`/`5xx` y distribución por `outcome`.
     2. **ByteTicket — Trace & Log Explorer:** filtros por `trace_id`, `request_id`, `service`, `status_code` y `outcome` sobre Loki para reconstruir el recorrido completo de una solicitud a través de todos los microservicios.
4. **Ciclo de vida en Docker Compose:**
   - `loki`, `alloy`, `prometheus` y `grafana` se levantan **por defecto** con `scripts/setup.{sh,bat}` (que informa `http://localhost:3000`), y quedan **excluidos** de `scripts/test.{sh,bat}` para no demorar la suite de pruebas local.

**Implicancias:**

- Positivas: cumplimiento estricto del ADR 005 sin excepciones, trazabilidad end-to-end en 1 clic por `trace_id`, dashboards versionados y reproducibles en Windows/macOS/Linux, y base de métricas lista para el *stress test* de Etapa III.
- Negativas / riesgos: suma 4 contenedores livianos (~420 MB RAM) y el puerto `3000` al stack de desarrollo; montar `/var/run/docker.sock:ro` en Alloy es aceptable en desarrollo local pero en producción debería reemplazarse por recolección sin socket privilegiado o DaemonSet administrado; la replicación del middleware en cada servicio genera código estructuralmente similar (se gestiona con exclusiones CPD de infraestructura en SonarCloud, igual que `health_service.py`).

**Criterio de verificación:** (1) los 6 servicios emiten logs JSON con el esquema unificado y el mismo `trace_id` en una compra `web -> gateway -> ticketing -> payments`; (2) ningún log contiene tokens, cookies, contraseñas ni `str(e)` crudo; (3) los 6 servicios responden HTTP 200 en su `/metrics` interno con `http_server_duration_seconds`, mientras el Gateway devuelve 404 ante `GET /metrics` externo; (4) `http://localhost:3000` carga ambos dashboards sin login manual mostrando métricas de Prometheus y logs en Loki; (5) `scripts/test.{sh,bat}` sigue pasando en verde sin levantar los 4 contenedores de observabilidad.
