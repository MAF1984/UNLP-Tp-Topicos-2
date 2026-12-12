## ADR 007: Sistema de recomendaciones semánticas (RAG vectorial + perfil)

**Estado:** Aceptado (rev. 2 — alineado con `08-recommendations-service` y clase de RAG/Agentes) · **Fecha:** 12/12/2026 · **Etapa:** II

**Drivers:** el enunciado y la Etapa II piden generar recomendaciones personalizadas según el historial/preferencias del cliente y comprender descripciones libres del usuario (*"algo tranqui para ir con chicos el sábado"*), explicando por qué se recomienda cada evento, sin afectar jamás el rendimiento ni la disponibilidad del portal o del flujo de compra.

**Contexto:** el modelo de lenguaje no conoce la cartelera ni las compras de ByteTicket, y pasar toda la cartelera en el prompt produce alto costo, latencia y *context rot*. Se requiere un microservicio propio que mantenga una réplica local alimentada por eventos de dominio (ADR 001, ADR 009) y combine recuperación semántica/híbrida, perfil del usuario y generación estructurada con degradación controlada.

**Alternativas consideradas:**

| Opción | Usuario nuevo (*cold start*) | Costo por consulta | Explica por qué | Indexación | Decisión |
| :--- | :--- | :--- | :---: | :--- | :---: |
| **(a) Filtrado colaborativo puro** | Sin historial no recomienda bien | Bajo (sin LLM) | No | Recalcular con compras | Descartada como único motor (se conserva co-compra y popularidad como señal/fallback) |
| **(b) RAG vectorial híbrido + perfil + LLM** | Usa lo que escribe (`?q=`) o populares | 1 llamada a LLM rápido (cacheada 10 min) | Sí, con salida estructurada | Embeddings por evento al publicarse/editarse | **Elegida** |
| **(c) GraphRAG (artistas y venues)** | Necesita al menos un gusto | 1 o más llamadas | Sí, con relaciones | Alto: LLM sobre todo el catálogo | Descartada para Etapa II por costo y complejidad de ingesta |

**Decisión:**

1. **Microservicio `recommendation` asíncrono (*Database per service* + *Command-side replica*):**
   - Base propia en el esquema PostgreSQL `reco` (rol `reco_svc`, ADR 001). Nunca lee bases de `Catalog` ni `Ticketing`.
   - Consumidores idempotentes en RabbitMQ (`ticketera.events`, tabla Inbox por `(message_id, consumer)`) para `catalog.event.published.v1`, `catalog.event.updated.v1`, `catalog.event.cancelled.v1` y `ticketing.order.paid.v1` (enriquecido retroactivamente con `user_id` y `event_id`).
   - Cada evento publicado o modificado se proyecta en `reco` y se indexa generando su embedding vectorial sobre `title`, `description`, `category`, `participants` y `venue_city`.

2. **Pipeline fijo RAG híbrido detrás de puertos (`RecommendationPort`, `EmbeddingPort`, `LLMRerankerPort`):**
   - **Modo A (`GET /recommendations`, sin `q`):** en la Home, para usuarios logueados con historial usa afinidad (categoría, participantes, organizador con decaimiento temporal de vida media 30 días + co-compra batch) y, si el LLM está disponible, genera un motivo corto por evento; para usuarios nuevos, anónimos o con personalización desactivada devuelve populares (sin llamar al LLM).
   - **Modo B (`GET /recommendations?q=...`, texto libre):** calcula el embedding de `q` y ejecuta **Hybrid Search** sobre la réplica local `reco` (similitud coseno de embeddings + coincidencia léxica/palabras clave + afinidad del perfil si hay sesión), filtrando estrictamente eventos no publicados, cancelados, pasados (`starts_at <= now`) o ya comprados, para obtener los **top-k candidatos reales**.
   - **LLM con salida estructurada y guardrail anti-alucinación:** un modelo rápido (ej. `gemini-2.5-flash` vía `LLMRerankerPort`, con fake determinístico en tests/CI) recibe **únicamente los top-k candidatos del retriever** y devuelve JSON validado con Pydantic (`event_id`, `motivo <= 140 chars`, `afinidad 0..1`). **El LLM no elige candidatos:** cualquier `event_id` que no pertenezca al top-k recuperado se descarta antes de responder.

3. **Degradación controlada (Circuit Breaker + Timeout + Caché):**
   - **LLM caído o lento:** el adaptador LLM aplica timeout y **Circuit Breaker** (mismo patrón que `Payments`). Si el LLM falla, excede timeout o no hay API key configurada, el servicio responde **HTTP 200 con el top-k del retriever/afinidad sin explicación** (`motivo: null`, `degraded: true`).
   - **Caché Redis:** resultados cacheados por usuario/consulta y populares con TTL de 10 min (ADR 004); si Redis cae, degrada a PostgreSQL `reco` sin devolver `5xx`.
   - **Servicio `recommendation` caído:** el API Gateway y ByteTicket Web aplican timeout acotado y degradación silenciosa para que la Home (`GET /`) siempre responda `200 OK` con el catálogo normal.

4. **Privacidad y Observabilidad (ADR 005 & ADR 013):**
   - Sin PII en eventos ni en `reco` (solo `user_id` interno). El cliente puede consultar/desactivar la personalización (`GET/PATCH /recommendations/preferences`) y borrar su historial (`DELETE /recommendations/preferences/history`).
   - El log HTTP JSON y las métricas Prometheus se extienden con **`llm_ms`** (latencia de llamada al LLM) y **`llm_tokens`** (tokens consumidos) para visualización en Grafana (`:3000`).

**Implicancias:**

- Positivas: entiende lenguaje natural y explica cada recomendación; totalmente desacoplado de `Catalog` y `Ticketing`; inmune a alucinaciones de IDs; degradable a 3 niveles (LLM -> top-k, Redis -> Postgres, servicio -> catálogo normal) y testeable 100% offline en CI sin consumir cuota de LLM.
- Negativas / riesgos: requiere un proveedor de embeddings/LLM en modo completo (con costo por token y latencia adicional cuando participa el LLM); las recomendaciones pueden tener leve retraso eventual tras publicar/comprar un evento.

**Criterio de verificación:** (1) ante `?q=` libre devuelve eventos semánticamente relevantes con `motivo <= 140` chars y `afinidad` en `[0, 1]`; (2) un `event_id` inventado por el LLM es descartado automáticamente (test explícito de anti-alucinación); (3) con el LLM caído o el Circuit Breaker abierto responde `200 OK` con top-k sin explicación (`degraded: true`); (4) un usuario con compras de un mismo tipo recibe mayoría de ese tipo y un usuario nuevo recibe populares; (5) procesar dos veces un mismo `message_id` no altera puntajes; (6) un usuario con personalización desactivada recibe solo populares; (7) nunca se recomiendan eventos pasados, cancelados o ya comprados; (8) con `recommendation` detenido, la Home de ByteTicket sigue cargando HTTP 200; (9) los logs JSON incluyen `llm_ms` y `llm_tokens`.

**Nota (06-catalog-ticketing-relay):** el contrato de `catalog.event.published.v1` y `catalog.event.cancelled.v1` queda confirmado en el ADR 014 (snapshot del evento con `title`, `description`, `category`, `owner_id`, `venue_city`, `participants`, `starts_at` y `status`, más `sections` en `published`); `catalog.event.updated.v1` mantiene al día categoría, descripción, ciudad y participantes. Recommendation toma su propia cola `recommendation.events` enlazada a los routing keys de Catalog y Ticketing; los eventos anteriores a que exista esa cola no se reenvían (replay fuera de alcance).
