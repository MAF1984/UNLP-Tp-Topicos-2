# Design — `08-recommendations-service`

## Context

Rama `E2-feature/08-recommendations-service`. Implementa el [ADR 007 (rev. 2)](../../../docs/adr/007-Sistema%20de%20recomendaciones.md) siguiendo los patrones de la cátedra para **Recomendaciones Semánticas (RAG + Perfil)** y respetando ADR 001 (Database-per-Service + Hexagonal), ADR 004 (caché 10 min), ADR 005 y ADR 013 (observabilidad JSON + Prometheus).

Contrato de eventos acordado con `06-catalog-ticketing-relay`:
- **Exchange:** `ticketera.events` (`topic`), envelope `{"message_id", "type", "version", "occurred_at", "trace_id", "aggregate_id", "payload"}`.
- **Eventos de Catalog:** `catalog.event.published.v1`, `catalog.event.updated.v1`, `catalog.event.cancelled.v1` con `event_id`, `title`, `category`, `owner_id`, `participants` (`[{"name", "role"}]`), `starts_at`, `status`, y opcionalmente `description` y `venue_city`.
- **Evento de Ticketing:** `ticketing.order.paid.v1` enriquecido retroactivamente con `user_id` y `event_id`.

## Goals / Non-Goals

**Goals:**
- Microservicio `recommendation` (`src/backend/recommendation/`, puerto interno `8003`) 100% desacoplado de las bases de `Catalog` y `Ticketing` (esquema `reco`, rol `reco_svc`).
- Pipeline RAG fijo: indexación de embeddings por evento -> Hybrid Search (similitud coseno + palabras clave + perfil/co-compra/popularidad) -> LLM rápido con salida estructurada Pydantic -> validación anti-alucinación -> respuesta explicada.
- Degradación en 3 niveles: LLM caído/CB abierto -> top-k sin explicación (`degraded: true`); Redis caído -> Postgres `reco`; servicio caído -> Home de ByteTicket `200 OK` sin bloque de recomendados.
- Tests 100% determinísticos y offline en CI mediante fakes de `EmbeddingPort` y `LLMRerankerPort`.

**Non-Goals:**
- Asistente conversacional con tools y `interrupt_on` (se implementa en un change separado `10-assistant-agent`).
- GraphRAG o fine-tuning de modelos.

## Architecture (Hexagonal)

```text
src/backend/recommendation/
├── Dockerfile
├── requirements.txt
├── alembic.ini
├── alembic/
│   ├── env.py
│   └── versions/0001_initial_reco_schema.py
└── recommendation_app/
    ├── domain/
    │   ├── models.py              # EventProjection, UserPurchase, UserPreference, Candidate, RecommendationItem
    │   ├── scoring.py             # Hybrid search puro (coseno + léxico + afinidad 30d + co-compra + popularidad)
    │   └── circuit_breaker.py     # Circuit Breaker puro (CLOSED / OPEN / HALF_OPEN) para llamadas al LLM
    ├── application/
    │   ├── ports.py               # RecommendationPort, EmbeddingPort, LLMRerankerPort, RecoUnitOfWork, RecoCachePort, TokenVerifierPort
    │   ├── ingestion_service.py   # Consumidor idempotente (Inbox) + indexación vectorial
    │   ├── recommendation_service.py  # Pipeline RAG + validación anti-alucinación + Circuit Breaker + caché Redis
    │   ├── preference_service.py  # GET/PATCH preferences + DELETE history + invalidación de caché
    │   └── copurchase_job.py      # Batch periódico de co-compra
    └── infrastructure/
        ├── db/                    # SQLAlchemy 2 async (esquema reco), repositorios y UoW
        ├── adapters/
        │   ├── embedding_adapter.py   # GeminiEmbeddingAdapter + LocalHashEmbeddingAdapter (fallback/dev sin API key)
        │   ├── llm_reranker.py        # GeminiLLMReranker (salida estructurada JSON/Pydantic) + NoopLLMReranker
        │   ├── redis_cache.py         # Caché TTL 10 min con degradación best-effort
        │   ├── rabbitmq_consumer.py   # Suscriptor a ticketera.events
        │   └── jwks_verifier.py       # Verificación JWT ES256 contra Identity JWKS
        ├── background.py          # Consumidor RabbitMQ + job periódico de co-compra
        └── api/
            ├── middlewares/request_logging.py  # Log JSON ADR 005 (+ llm_ms, llm_tokens) + Prometheus /metrics
            └── routes/            # recommendations.py, preferences.py, health.py
```

## Modelo de Datos (Esquema `reco`)

| Tabla | Columnas clave | Propósito |
| :--- | :--- | :--- |
| `reco.inbox_events` | `(message_id, consumer)` PK, `received_at` | Idempotencia de consumidores RabbitMQ |
| `reco.event_projections` | `event_id` PK, `title`, `description`, `category`, `owner_id`, `venue_city`, `participants` (JSONB), `starts_at`, `status`, `embedding` (JSONB `list[float]`), `purchase_count`, `updated_at` | Réplica local + índice vectorial propio (sin requerir extensión `pgvector` en imagen `postgres:16-alpine`) |
| `reco.user_purchases` | `(user_id, event_id, order_id)` PK, `purchased_at`, `category`, `owner_id`, `participants` (JSONB) | Historial de compras sin PII para afinidad y exclusión |
| `reco.user_preferences` | `user_id` PK, `personalization_enabled` (bool, default `true`), `updated_at` | Control de opt-out |
| `reco.event_copurchases` | `(event_id, related_event_id)` PK, `score` (float), `computed_at` | Matriz precalculada de co-compra |

> **Decisión sobre almacenamiento de vectores:** guardar `embedding` como `JSONB` (array de floats normalizados) y calcular similitud coseno en dominio puro evita cambiar la imagen base `postgres:16-alpine` compartida por todo el stack (que no trae `pgvector` preinstalado) y permite que el índice vectorial corra sin cambios en CI y en Docker Desktop Windows/macOS. Si el catálogo crece a cientos de miles de eventos en producción, el repositorio es un adaptador reemplazable por `pgvector` o Qdrant sin tocar dominio ni casos de uso.

## Contrato Estructurado del LLM y Anti-Alucinación

```python
class LLMRecommendationItem(BaseModel):
    event_id: str
    motivo: str = Field(max_length=140)
    afinidad: float = Field(ge=0.0, le=1.0)

class LLMRecommendationResponse(BaseModel):
    recomendaciones: list[LLMRecommendationItem]
```

**Reglas duras en `RecommendationService`:**
1. El retriever filtra primero los eventos elegibles (`status == "PUBLISHED"`, `starts_at > now`, no en `user_purchases`) y calcula el score híbrido:
   - Si viene `q`: `0.50 * cosine(emb(q), emb(ev)) + 0.30 * lexical_match(q, ev) + 0.15 * profile_affinity + 0.05 * popularity`.
   - Sin `q` (usuario con historial): `0.60 * affinity_30d + 0.30 * copurchase + 0.10 * popularity`.
   - Sin `q` (anónimo / sin historial / opt-out): `popularity` (no invoca LLM).
2. Selecciona **top-k candidatos** (default `k = max(limit * 2, 10)`).
3. Si corresponde invocar LLM y el Circuit Breaker lo permite, envía **solo esos top-k candidatos** (id, título, descripción corta, categoría, ciudad, fecha, artistas) + `q` / resumen de gustos.
4. **Anti-alucinación:** filtra la respuesta del LLM conservando únicamente `item.event_id in valid_candidate_ids` (sin duplicados), recortando `motivo` a 140 chars si hiciera falta. Si tras filtrar no quedan ítems válidos o el LLM falla/timeout, degrada al top-k del retriever con `motivo=None` y `degraded=True`.
5. Registra `llm_ms` y `llm_tokens` en el `ContextVar` del request para que el middleware JSON los emita a Loki/Grafana.

## Flujos (Secuencia Mermaid)

### 1. Indexación asíncrona (Command-side replica)
```mermaid
sequenceDiagram
    autonumber
    participant C as Catalog / Ticketing
    participant R as RabbitMQ (ticketera.events)
    participant RC as Recommendation Consumer
    participant E as EmbeddingPort
    participant DB as PostgreSQL (schema: reco)
    participant RD as Redis

    C->>R: catalog.event.{published,updated,cancelled}.v1 / ticketing.order.paid.v1
    R->>RC: envelope (message_id, trace_id, payload)
    RC->>DB: INSERT reco.inbox_events (message_id, consumer) ON CONFLICT DO NOTHING
    alt Redelivery (ya procesado)
        RC-->>R: ack
    else Primera vez
        opt Evento publicado o actualizado
            RC->>E: embed(title + description + category + participants + city)
            E-->>RC: vector[float]
        end
        RC->>DB: upsert event_projections / insert user_purchases + commit
        RC--)RD: invalidar caché (best-effort)
        RC-->>R: ack
    end
```

### 2. Consulta RAG con Circuit Breaker y degradación
```mermaid
sequenceDiagram
    autonumber
    participant B as Navegador
    participant W as ByteTicket Web (:8080)
    participant G as API Gateway (:8000)
    participant RC as Recommendation (:8003)
    participant RD as Redis (TTL 10m)
    participant DB as PostgreSQL (reco)
    participant L as LLMRerankerPort (Gemini + CB)

    B->>W: GET /?q=algo+tranqui+para+ir+con+chicos
    W->>G: GET /recommendations?q=...&limit=5 (Bearer opcional)
    G->>RC: GET /recommendations?q=...&limit=5 (X-Request-ID, traceparent)
    alt Cache hit
        RC->>RD: GET byteticket:reco:...
        RD-->>RC: JSON cacheado
    else Cache miss / Redis caído
        RC->>DB: leer proyecciones, compras, preferencias y co-compras
        RC->>RC: Hybrid Search -> top-k candidatos reales
        alt LLM habilitado y Circuit Breaker CLOSED
            RC->>L: rerank_and_explain(q, profile, top_k) [timeout 2.5s]
            alt Respuesta válida
                L-->>RC: JSON Pydantic (items, llm_ms, llm_tokens)
                RC->>RC: Anti-alucinación (descarta IDs fuera de top-k)
            else Timeout / Error / CB OPEN
                RC->>RC: Fallback: top-k sin explicación (degraded=true)
            end
        end
        RC--)RD: SETEX 600s (best-effort)
    end
    RC-->>G: 200 OK {items, personalized, degraded}
    G-->>W: 200 OK
    W-->>B: Home + tarjetas recomendadas con motivo
```

## Integración en Gateway, Web y Observabilidad

- **Gateway:**
  - `GET /recommendations`: `public=True`, `upstream="recommendation"` (timeout `3.5 s` configurable vía `RECOMMENDATION_TIMEOUT_S`, suficiente para 1 llamada a LLM rápido + margen; si `recommendation` tarda más o cae, la web degrada silenciosamente).
  - `GET/PATCH /recommendations/preferences` y `DELETE /recommendations/preferences/history`: `public=False`, `allowed_roles=ALL_AUTHENTICATED_ROLES`, `upstream="recommendation"`.
- **ByteTicket Web (`src/frontend/`):**
  - En `events.html`: caja de recomendación semántica *"¿Qué tenés ganas de hacer?"* (`GET /?q=...`) + sección **"Recomendados para vos"** mostrando el `motivo` debajo de cada evento (y degradando silenciosamente a `200 OK` si `recommendation` no responde).
  - Controles para que el cliente autenticado active/desactive personalización y borre su historial de preferencias.
- **Observabilidad:**
  - `request_logging.py` de `recommendation` emite el esquema ADR 005 extendido con `llm_ms` y `llm_tokens`, y expone `GET /metrics` (`http_server_duration_seconds`, `http_requests_total`, `llm_request_duration_seconds`, `llm_tokens_total`).
  - Se registra `recommendation:8003` en `prometheus.yml` y `recommendation` en `byteticket-trace-logs.json`.

## Risks / Trade-offs

- **Sin `GEMINI_API_KEY` en local/CI:** el servicio arranca con `LocalHashEmbeddingAdapter` (embeddings determinísticos locales basados en n-gramas) y `NoopLLMReranker` (degradación a top-k sin explicación), de modo que `scripts/setup` y `scripts/test` funcionan 100% sin requerir credenciales externas; al definir `GEMINI_API_KEY` en el entorno se activan automáticamente Gemini Embeddings y `gemini-2.5-flash`.
- **Latencia con LLM:** cuando participa el LLM la respuesta puede tardar 0.5–2 s; la caché Redis de 10 min evita repetir llamadas en recargas de la Home, y el Circuit Breaker corta tras fallos consecutivos.
- **Payload enriquecido de Catalog (`description`, `venue_city`):** el consumidor de `recommendation` acepta `description` y `venue_city` como opcionales (fallback a cadena vacía) para funcionar tanto con el payload actual como con el enriquecido en `06-catalog-ticketing-relay`.
