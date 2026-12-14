# Recommendation Service (`recommendation_app`)

Microservicio de **Recomendaciones Semánticas e Inteligentes** de ByteTicket. Construye una proyección local desacoplada del catálogo y del historial de compras (patrón *Command-Side Replica* vía RabbitMQ), y ejecuta un **pipeline RAG híbrido** que combina similitud vectorial, coincidencia léxica, perfil de compras con decaimiento temporal (30 días), co-compra *batch* y re-ranking explicable con LLM (`gemini-2.5-flash` opcional), protegido por **guardrail anti-alucinación** y **Circuit Breaker**.

| Atributo | Valor |
| :--- | :--- |
| **Puerto interno (Docker)** | `8003` *(solo accesible en la red interna, detrás del API Gateway con timeout `3.5 s`)* |
| **Persistencia** | PostgreSQL 16 — esquema aislado `reco` (rol mínimo privilegio `reco_svc`) |
| **Caché** | Redis 7 (`redis`, TTL 10 min, degradable transparentemente a PostgreSQL) |
| **Mensajería** | RabbitMQ — **consume** cola durable `recommendation.events` en `ticketera.events` |
| **Contrato OpenAPI** | [`docs/api/recommendation.openapi.yaml`](../../../docs/api/recommendation.openapi.yaml) |
| **ADRs relacionados** | [ADR 001](../../../docs/adr/001-Arquitectura%20base%20de%20microservicios.md) · [ADR 005](../../../docs/adr/005-Observabilidad,%20bitácora%20de%20solicitudes%20HTTP%20y%20auditoría.md) · [ADR 007 rev. 2](../../../docs/adr/007-Sistema%20de%20recomendaciones.md) · [ADR 013](../../../docs/adr/013-Stack%20de%20agregación%20de%20logs,%20métricas%20y%20dashboard%20de%20observabilidad.md) |
| **Specs OpenSpec** | [`recommendation-engine`](../../../openspec/specs/recommendation-engine/spec.md) |

---

## 1. ¿Qué hace este servicio?

- **Cero llamadas síncronas a Catalog o Ticketing:** mantiene su propia proyección de eventos y compras en el esquema `reco`, alimentada por eventos RabbitMQ con deduplicación idempotente (`reco.inbox_events`). Así, una caída de Catalog o Ticketing nunca impide recomendar.
- **Pipeline RAG híbrido y determinístico:**
  1. **Recuperación híbrida + perfil (`domain/scoring.py`):** combina similitud coseno sobre embeddings + coincidencia léxica sobre título, descripción, categoría, ciudad y participantes + afinidad histórica del usuario (con decaimiento exponencial de 30 días) + matriz de co-compra *batch* (`copurchase_job.py`) + popularidad. Filtra automáticamente eventos pasados, cancelados, no publicados o ya comprados por el usuario.
  2. **Re-ranking y explicación con LLM (`LLMRerankerPort`):** recibe **únicamente los top-k candidatos reales** devueltos por el retriever y exige salida JSON validada por Pydantic (`event_id`, `motivo <= 140 caracteres`, `afinidad 0..1`).
  3. **Guardrail anti-alucinación + Circuit Breaker (`domain/circuit_breaker.py`):** descarta cualquier `event_id` que no pertenezca al conjunto recuperado; si el LLM falla, excede timeout o no hay `GEMINI_API_KEY`, responde `200 OK` con `degraded: true` y el ranking top-k determinístico (`motivo: null`).
- **Privacidad, opt-out y sin PII:** nunca almacena emails ni nombres personales (solo `user_id` del JWT). Los usuarios pueden desactivar la personalización (`PATCH /recommendations/preferences`) o borrar su historial completo (`DELETE /recommendations/preferences/history`), invalidando su caché al instante.
- **100% funcional sin API keys:** por defecto usa `LocalHashEmbeddingAdapter` + `NoopLLMReranker`; al configurar `GEMINI_API_KEY` en `.env`, activa `GeminiEmbeddingAdapter` y `GeminiLLMReranker`.

---

## 2. Arquitectura Interna y Contexto

```mermaid
flowchart LR
    GW["API Gateway (:8000)<br/>timeout 3.5 s"] -->|"HTTP /recommendations*"| API
    RMQ(("RabbitMQ<br/>ticketera.events")) -->|"recommendation.events<br/>catalog.event.* · order.paid"| CONS

    subgraph Recommendation["Recommendation Service (:8003)"]
        API["Infrastructure / API<br/>routes: recommendations · preferences<br/>health · jwks_verifier"]
        CONS["RabbitMQConsumer"]
        APP["Application<br/>RecommendationService · IngestionService<br/>PreferenceService · CopurchaseJob"]
        DOM["Domain<br/>Hybrid Scoring · CircuitBreaker<br/>Models"]
        EMB["EmbeddingPort<br/>LocalHash / Gemini"]
        LLM["LLMRerankerPort<br/>Noop / Gemini 2.5 Flash"]
        CAC["RedisCacheAdapter<br/>(TTL 10 min, degradable)"]
        UOW["Postgres UoW (SQLAlchemy Core)"]

        API --> APP
        CONS --> APP
        APP --> DOM
        APP --> EMB
        APP --> LLM
        APP --> CAC
        APP --> UOW
    end

    UOW --> PG[("PostgreSQL 16<br/>esquema: reco<br/>rol: reco_svc")]
    CAC --> RED[("Redis 7")]
    LLM -.->|"opcional si GEMINI_API_KEY"| GEM["Google Gemini API"]
    API -.->|"JWKS opcional"| ID["Identity (:8001)"]

    classDef edge fill:#1e3a8a,stroke:#60a5fa,color:#ffffff
    classDef app fill:#134e4a,stroke:#2dd4bf,color:#f0fdfa
    classDef dom fill:#4c1d95,stroke:#a78bfa,color:#f5f3ff
    classDef adp fill:#1e293b,stroke:#94a3b8,color:#f1f5f9
    classDef db fill:#0c4a6e,stroke:#38bdf8,color:#f0f9ff
    classDef redis fill:#7f1d1d,stroke:#f87171,color:#fef2f2
    classDef mq fill:#7c2d12,stroke:#fb923c,color:#fff7ed
    classDef ai fill:#831843,stroke:#f472b6,color:#fdf2f8
    classDef sec fill:#78350f,stroke:#fbbf24,color:#fffbeb

    class GW,API edge
    class APP app
    class DOM dom
    class CONS,EMB,CAC,UOW adp
    class LLM,GEM ai
    class PG db
    class RED redis
    class RMQ mq
    class ID sec
    style Recommendation fill:transparent,stroke:#ec4899,stroke-width:2px
```

---

## 3. Flujos Principales de Funcionamiento

### 3.1. Pipeline RAG con Guardrail Anti-Alucinación y Circuit Breaker

```mermaid
sequenceDiagram
    actor U as Usuario / Web BFF
    participant REC as Recommendation (:8003)
    participant RED as Redis (caché)
    participant PG as PostgreSQL (reco)
    participant LLM as Gemini LLM (opcional)

    rect rgba(59, 130, 246, 0.12)
    U->>REC: GET /recommendations?q=algo tranqui para chicos&limit=5 (+ JWT opcional)
    REC->>REC: Si hay JWT, valida ES256 vía JWKS y verifica opt-out
    REC->>RED: Buscar resultado cacheado (clave por user/query/limit)
    end
    alt Cache HIT
        RED-->>REC: Respuesta cacheada
        REC-->>U: 200 OK
    else Cache MISS (o Redis caído)
        rect rgba(16, 185, 129, 0.12)
        REC->>PG: Leer event_projections vigentes + user_purchases + event_copurchases
        REC->>REC: Embedding de q + Hybrid Scoring (vector + léxico + perfil 30d + co-compra)
        REC->>REC: Seleccionar top-k candidatos reales
        end
        alt GEMINI_API_KEY presente y Circuit Breaker cerrado
            rect rgba(236, 72, 153, 0.12)
            REC->>LLM: Re-rankear y explicar SOLO estos top-k candidatos (JSON estricto)
            alt Respuesta válida
                LLM-->>REC: [{event_id, motivo, afinidad}]
                REC->>REC: Guardrail: descartar cualquier event_id fuera del top-k real
            else Timeout / Error / Circuito abierto
                REC->>REC: Degradar limpiamente (degraded=true, motivo=null)
            end
            end
        else Modo offline (sin API key)
            REC->>REC: Retornar top-k determinístico (degraded=true)
        end
        REC->>RED: Guardar en caché (TTL 10 min)
        REC-->>U: 200 OK {items, degraded}
    end
```

### 3.2. Ingesta asíncrona (Command-Side Replica)

```mermaid
flowchart LR
    CAT["Catalog<br/>published / updated / cancelled"] --> RMQ(("ticketera.events"))
    TCK["Ticketing<br/>ticketing.order.paid.v1"] --> RMQ
    RMQ --> Q["Cola: recommendation.events"]
    Q --> ING["IngestionService"]
    ING --> INB{"¿message_id ya en<br/>reco.inbox_events?"}
    INB -- Sí --> SKIP["Descartar duplicado"]
    INB -- No --> PROJ["Actualizar event_projections<br/>(genera embedding) o user_purchases"]
    PROJ --> BATCH["CopurchaseJob<br/>recalcula afinidad co-compra"]

    classDef prod fill:#1e3a8a,stroke:#60a5fa,color:#ffffff
    classDef mq fill:#7c2d12,stroke:#fb923c,color:#fff7ed
    classDef app fill:#134e4a,stroke:#2dd4bf,color:#f0fdfa
    classDef dec fill:#4c1d95,stroke:#a78bfa,color:#f5f3ff
    classDef db fill:#0c4a6e,stroke:#38bdf8,color:#f0f9ff
    classDef skip fill:#334155,stroke:#94a3b8,color:#e2e8f0

    class CAT,TCK prod
    class RMQ,Q mq
    class ING,BATCH app
    class INB dec
    class PROJ db
    class SKIP skip
```

---

## 4. API HTTP y Control de Acceso

Contrato formal completo en [`docs/api/recommendation.openapi.yaml`](../../../docs/api/recommendation.openapi.yaml).

| Método y Ruta | Auth | Descripción |
| :--- | :---: | :--- |
| `GET /recommendations?q=&limit=5` | Opcional (JWT `ES256`) | Recomendaciones personalizadas (si hay JWT y personalización activa), por consulta libre `q`, o populares en *cold-start* (`limit`: `1..50`) |
| `GET /recommendations/preferences` | Bearer JWT | Consulta `{"personalization_enabled": bool}` del usuario autenticado |
| `PATCH /recommendations/preferences` | Bearer JWT | Activa o desactiva la personalización (`opt-out`) e invalida caché del usuario |
| `DELETE /recommendations/preferences/history` | Bearer JWT | Borra el historial de compras en `reco.user_purchases` e invalida caché |
| `GET /health` | Pública | Sonda de salud y conectividad a PostgreSQL |
| `GET /metrics` | Interna | Métricas Prometheus (`:8003` interno) |

---

## 5. Modelo de Datos (Esquema `reco`) y Eventos

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {'primaryColor': '#312e81', 'primaryTextColor': '#ffffff', 'primaryBorderColor': '#818cf8', 'lineColor': '#818cf8', 'textColor': '#f8fafc', 'attributeBackgroundColorOdd': '#1e293b', 'attributeBackgroundColorEven': '#0f172a'}}}%%
erDiagram
    EVENT_PROJECTIONS {
        varchar event_id PK
        varchar title
        text description
        varchar category
        varchar owner_id
        varchar venue_city
        jsonb participants
        timestamptz starts_at
        varchar status
        jsonb embedding
        int purchase_count
        timestamptz updated_at
    }
    USER_PURCHASES {
        varchar user_id PK
        varchar event_id PK
        varchar order_id PK
        timestamptz purchased_at
        varchar category
        varchar owner_id
        jsonb participants
    }
    USER_PREFERENCES {
        varchar user_id PK
        boolean personalization_enabled
        timestamptz updated_at
    }
    EVENT_COPURCHASES {
        varchar event_id PK
        varchar related_event_id PK
        float score
        timestamptz computed_at
    }
    INBOX_EVENTS {
        varchar message_id PK
        varchar consumer PK
        timestamptz received_at
    }
```

### Eventos consumidos (cola `recommendation.events` en `ticketera.events`)
- `catalog.event.published.v1`, `catalog.event.updated.v1`, `catalog.event.cancelled.v1`: mantienen actualizada `event_projections` y recalculan el vector de *embedding*.
- `ticketing.order.paid.v1`: registra la compra en `user_purchases` (con `user_id` y `event_id`), incrementa `purchase_count` y alimenta la co-compra.

---

## 6. Configuración, Observabilidad y Comandos Docker

| Variable | Por defecto (Compose) | Efecto |
| :--- | :--- | :--- |
| `PORT` | `8003` | Puerto interno del servicio |
| `RECO_DATABASE_URL` | `postgresql+asyncpg://reco_svc:...@postgres:5432/ticketera_db` | Conexión de runtime limitada al esquema `reco` |
| `REDIS_HOST` / `REDIS_PORT` | `redis` / `6379` | Caché de recomendaciones (TTL 10 min, degradable) |
| `IDENTITY_JWKS_URL` | `http://identity:8001/.well-known/jwks.json` | Claves públicas para validar JWT opcional/preferencias |
| `GEMINI_API_KEY` | vacío *(modo offline)* | Si está configurada en `.env`, activa embeddings y re-ranking con Gemini real |
| `GEMINI_MODEL` / `GEMINI_EMBEDDING_MODEL` | `gemini-2.5-flash` / `text-embedding-004` | Modelos de generación y embeddings al usar Gemini API |

### Observabilidad (ADR 005 & ADR 013)
- **Logs JSON:** incluyen `service="recommendation"`, `trace_id`, `request_id`, `llm_ms` y `llm_tokens`.
- **Métricas Prometheus (`GET /metrics`):** `http_server_duration_seconds`, `llm_request_duration_seconds` y `llm_tokens_total`.

### Comandos útiles (Docker-Only)

```bash
# Levantar Recommendation y dependencias
docker compose up -d --build postgres redis rabbitmq recommendation gateway

# Poblar 20 eventos variados de demo para probar recomendaciones
bash scripts/seed_demo.sh

# Correr tests de Recommendation (scoring, guardrail, breaker, ingesta, API)
docker compose --profile test run --rm test-runner pytest src/backend/tests/recommendation -v
```
