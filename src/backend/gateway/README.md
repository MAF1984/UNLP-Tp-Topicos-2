# API Gateway (`gateway_app`)

Punto único de entrada HTTP de la plataforma **ByteTicket**. Centraliza el enrutamiento declarativo con **denegación por defecto**, la validación temprana de tokens JWT `ES256`, el control de acceso basado en roles (**RBAC**), la propagación de trazas distribuidas (`X-Request-ID` y W3C `traceparent`), la bitácora HTTP estructurada y el *pooling* de conexiones persistentes hacia todos los microservicios backend.

| Atributo | Valor |
| :--- | :--- |
| **Puerto expuesto al host** | `8000` (`http://localhost:8000`) |
| **Puerto interno de métricas** | `9100` (`:9100/metrics` — nunca expuesto en `:8000`) |
| **Persistencia propia** | Ninguna (servicio *stateless*; verifica conectividad a Postgres/Redis/RabbitMQ en `GET /health`) |
| **ADRs relacionados** | [ADR 001](../../../docs/adr/001-Arquitectura%20base%20de%20microservicios.md) · [ADR 005](../../../docs/adr/005-Observabilidad,%20bitácora%20de%20solicitudes%20HTTP%20y%20auditoría.md) · [ADR 010](../../../docs/adr/010-Autenticación%20y%20autorización.md) · [ADR 012](../../../docs/adr/012-Requisitos%20no%20funcionales%20cuantificados.md) · [ADR 013](../../../docs/adr/013-Stack%20de%20agregación%20de%20logs,%20métricas%20y%20dashboard%20de%20observabilidad.md) |
| **Specs OpenSpec** | [`gateway-health`](../../../openspec/specs/gateway-health/spec.md) · [`gateway-rbac`](../../../openspec/specs/gateway-rbac/spec.md) · [`gateway-http-logging`](../../../openspec/specs/gateway-http-logging/spec.md) · [`gateway-upstream-pooling`](../../../openspec/specs/gateway-upstream-pooling/spec.md) |

---

## 1. ¿Qué hace este servicio?

- **Denegación por defecto y tabla declarativa (`route_table.py`):** toda ruta que no figure explícitamente en `ROUTE_TABLE` responde `404`. Rutas internas como `/payments`, `/webhooks/gateway` o `/metrics` en el puerto `:8000` nunca son alcanzables desde el exterior.
- **Autenticación y RBAC en el borde:** valida la firma `ES256` del JWT contra la caché local del JWKS de Identity (`jwks_verifier.py`) y verifica que el `role` del token pertenezca a `allowed_roles` de la ruta (ej. solo `client` compra; solo `admin` aprueba devoluciones o gestiona usuarios).
- **Defensa en profundidad y saneamiento de cabeceras:** descarta cualquier cabecera `X-User-*` enviada por el cliente (para evitar *header spoofing*), reenvía `Authorization`, `Idempotency-Key`, `If-Match` y `X-Admission-Token` tal cual, e inyecta `X-Request-ID` y `traceparent`.
- **Pool persistente de conexiones HTTP (`15-gateway-connection-pool`):** mantiene **un `httpx.AsyncClient` persistente con *keep-alive* por cada upstream**, evitando crear una conexión TCP por solicitud y manteniendo la latencia `p95` bajo carga masiva en milisegundos.
- **Timeouts diferenciados por upstream:** `5 s` por defecto (`identity`, `catalog`, `waiting-room`), `10 s` para `ticketing` (porque `POST /orders` invoca a `payments` con hasta `6 s` de margen) y `3.5 s` para `recommendation` (`RECOMMENDATION_TIMEOUT_S`).
- **Bitácora HTTP estructurada y métricas aisladas:** registra cada solicitud en JSON (`service`, `trace_id`, `request_id`, `method`, `path`, `status_code`, `duration_ms`, `auth_ms`) y expone métricas Prometheus únicamente en el puerto interno `:9100/metrics`.

---

## 2. Arquitectura Interna y Mapa de Upstreams

```mermaid
flowchart LR
    CLI["Clientes API / Web BFF (:8080)<br/>k6 Stress Tests"] -->|"HTTP :8000"| MW

    subgraph GW["API Gateway (:8000 · métricas :9100)"]
        MW["Middleware Pipeline<br/>Request Logging · Traceparent<br/>RBAC & JWT Check"]
        RBAC["Application<br/>RbacService · HealthService"]
        DOM["Domain<br/>RoutePolicy · AuthModels"]
        RT["route_table.py<br/>Tabla Declarativa"]
        JWKS["JWKS Verifier<br/>(caché 10 min)"]
        POOL["HttpxUpstreamProxy<br/>1 pool keep-alive por upstream"]

        MW --> RBAC
        RBAC --> DOM
        RBAC --> RT
        RBAC --> JWKS
        MW --> POOL
    end

    POOL -->|"5 s"| ID["identity :8001"]
    POOL -->|"5 s"| CAT["catalog :8002"]
    POOL -->|"10 s"| TCK["ticketing :8000"]
    POOL -->|"3.5 s"| REC["recommendation :8003"]
    POOL -->|"5 s"| WR["waiting-room :8004"]
    JWKS -.->|"/.well-known/jwks.json"| ID

    PAY["payments :8000<br/>(INTERNO — NO EXPUESTO)"]
    TCK -.->|"solo red interna"| PAY

    PROM["Prometheus"] -.->|"GET :9100/metrics"| GW

    classDef edge fill:#1e3a8a,stroke:#60a5fa,color:#ffffff
    classDef app fill:#134e4a,stroke:#2dd4bf,color:#f0fdfa
    classDef dom fill:#4c1d95,stroke:#a78bfa,color:#f5f3ff
    classDef sec fill:#78350f,stroke:#fbbf24,color:#fffbeb
    classDef adp fill:#1e293b,stroke:#94a3b8,color:#f1f5f9
    classDef svc fill:#0c4a6e,stroke:#38bdf8,color:#f0f9ff
    classDef priv fill:#7f1d1d,stroke:#f87171,color:#fef2f2
    classDef obs fill:#064e3b,stroke:#34d399,color:#ecfdf5

    class CLI,MW edge
    class RBAC app
    class DOM dom
    class JWKS sec
    class RT,POOL adp
    class ID,CAT,TCK,REC,WR svc
    class PAY priv
    class PROM obs
    style GW fill:transparent,stroke:#6366f1,stroke-width:2px
```

---

## 3. Flujo de una Solicitud a través del Gateway

```mermaid
sequenceDiagram
    actor C as Cliente / Web BFF
    participant GW as API Gateway (:8000)
    participant JWKS as Caché JWKS (en memoria)
    participant UP as Microservicio Upstream

    rect rgba(59, 130, 246, 0.12)
    C->>GW: HTTP Request (ej. POST /holds + Authorization + X-Admission-Token)
    GW->>GW: Genera/propaga X-Request-ID y traceparent
    GW->>GW: Elimina cualquier header X-User-* entrante
    GW->>GW: Busca coincidencia en ROUTE_TABLE (por segmentos)
    end
    alt Ruta no registrada
        GW-->>C: 404 ROUTE_NOT_FOUND
    else Ruta protegida
        rect rgba(245, 158, 11, 0.12)
        GW->>JWKS: Verifica firma ES256, exp, iss, aud y kid
        end
        alt Token inválido / vencido
            GW-->>C: 401 UNAUTHENTICATED
        else Rol no autorizado en allowed_roles
            GW-->>C: 403 FORBIDDEN_ROLE
        else Autorizado (o ruta pública)
            rect rgba(16, 185, 129, 0.12)
            GW->>UP: Reenvía por pool HTTP persistente (timeout por upstream)
            alt Upstream caído o timeout
                GW-->>C: 503 UPSTREAM_UNAVAILABLE / 504 UPSTREAM_TIMEOUT
            else Respuesta del upstream
                UP-->>GW: Status + Headers (X-Cache, Retry-After...) + Body
                GW->>GW: Emite log JSON (duration_ms, auth_ms) y métrica Prometheus
                GW-->>C: Respuesta intacta + X-Request-ID
            end
            end
        end
    end
```

---

## 4. Tabla Completa de Rutas y Políticas RBAC

Fuente de verdad: [`gateway_app/infrastructure/route_table.py`](./gateway_app/infrastructure/route_table.py).

### 4.1. Locales (Gateway) y Salud
| Método y Ruta | Roles permitidos | Upstream |
| :--- | :--- | :---: |
| `GET /health` | Pública | `local` |
| `GET /admin/ping` | `admin` | `local` |

### 4.2. Identity (`IDENTITY_SERVICE_URL`, timeout `5 s`)
| Método y Ruta | Roles permitidos |
| :--- | :--- |
| `GET /.well-known/jwks.json` | Pública |
| `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh` | Pública |
| `GET /auth/me`, `POST /auth/logout` | `admin`, `event_owner`, `client` |
| `GET /admin/users`, `PATCH /admin/users/{user_id}/role`, `PATCH /admin/users/{user_id}/status` | `admin` |

### 4.3. Catalog (`CATALOG_SERVICE_URL`, timeout `5 s`)
| Método y Ruta | Roles permitidos |
| :--- | :--- |
| `GET /events`, `GET /events/search`, `GET /events/{event_id}` | Pública |
| `GET /events/{event_id}/sections`, `GET /events/{event_id}/sections/{section_id}/seats` | Pública |
| `GET /events/mine`, `POST /events`, `PATCH /events/{event_id}` | `admin`, `event_owner` |
| `POST /events/{event_id}/publish`, `POST /events/{event_id}/cancel` | `admin`, `event_owner` |
| `POST /events/{event_id}/sections`, `PATCH /.../sections/{section_id}`, `DELETE /.../sections/{section_id}` | `admin`, `event_owner` |

### 4.4. Ticketing (`TICKETING_SERVICE_URL`, timeout `10 s`)
| Método y Ruta | Roles permitidos |
| :--- | :--- |
| `GET /events/{event_id}/availability` | Pública |
| `POST /holds`, `DELETE /holds/{hold_id}` | `client` |
| `POST /orders`, `GET /orders`, `GET /orders/{order_id}` | `client` |
| `POST /refunds` | `client` |
| `GET /refunds`, `GET /refunds/{refund_id}` | `client`, `admin` |
| `POST /refunds/{refund_id}/approve`, `POST /refunds/{refund_id}/reject` | `admin` |

### 4.5. Waiting Room (`WAITING_ROOM_SERVICE_URL`, timeout `5 s`)
| Método y Ruta | Roles permitidos |
| :--- | :--- |
| `POST /waiting-room/events/{event_id}/join` | `client` |
| `GET /waiting-room/events/{event_id}/position` | `client` |
| `DELETE /waiting-room/events/{event_id}/position` | `client` |

### 4.6. Recommendation (`RECOMMENDATION_SERVICE_URL`, timeout `3.5 s`)
| Método y Ruta | Roles permitidos |
| :--- | :--- |
| `GET /recommendations` | Pública *(JWT opcional reenviado)* |
| `GET /recommendations/preferences`, `PATCH /recommendations/preferences`, `DELETE /recommendations/preferences/history` | `admin`, `event_owner`, `client` |

> **Nota sobre precedencia de rutas:** el matcheo en `ROUTE_TABLE` es ordenado y por segmentos. Por eso `GET /events/search` y `GET /events/mine` se declaran **antes** de `GET /events/{event_id}`, evitando que `"search"` o `"mine"` se interpreten como UUID.

---

## 5. Cómo Registrar Nuevas Rutas y Upstreams

Para exponer un endpoint nuevo **no hace falta editar el middleware**:
1. Agregar una entrada `RoutePolicy(...)` en `gateway_app/infrastructure/route_table.py`.
2. Si es un nuevo microservicio, registrar su URL en `HttpxUpstreamProxy` (`gateway_app/infrastructure/adapters/identity_proxy.py`), `docker-compose.yml` y `.env.example`.
3. En tests, reutilizar `TestJWTFactory` (`src/backend/tests/shared/jwt_factory.py`) para emitir JWTs `ES256` sin levantar Identity.

---

## 6. Configuración, Observabilidad y Comandos Docker

### Variables de entorno del pool de conexiones y upstreams

| Variable | Por defecto | Efecto |
| :--- | :-: | :--- |
| `PORT` | `8000` | Puerto HTTP público del Gateway |
| `METRICS_SERVER_ENABLED` / `METRICS_PORT` | `true` / `9100` | Servidor HTTP interno exclusivo para scraping de Prometheus |
| `GATEWAY_POOL_MAX_CONNECTIONS` | `200` | Conexiones simultáneas máximas por upstream |
| `GATEWAY_POOL_MAX_KEEPALIVE` | `100` | Conexiones inactivas abiertas en pool por upstream |
| `GATEWAY_POOL_KEEPALIVE_EXPIRY_S` | `4.0` | TTL de conexión inactiva (menor que el `5 s` de uvicorn en los upstreams) |
| `IDENTITY_SERVICE_URL` | `http://identity:8001` | Upstream de Identity y fuente del JWKS |
| `CATALOG_SERVICE_URL` | `http://catalog:8002` | Upstream de Catalog |
| `TICKETING_SERVICE_URL` | `http://ticketing:8000` | Upstream de Ticketing (timeout `10 s`) |
| `RECOMMENDATION_SERVICE_URL` / `RECOMMENDATION_TIMEOUT_S` | `http://recommendation:8003` / `3.5` | Upstream y timeout de Recommendation |
| `WAITING_ROOM_SERVICE_URL` | `http://waiting-room:8004` | Upstream de Waiting Room |

### Notas sobre contratos de error
- Los errores originados en el propio Gateway usan el envelope `{"error": {"code", "message", "request_id"}}` (por ejemplo `401`, `403`, `404`, `503`, `504`).
- Los errores originados en un microservicio upstream pasan sin alterar el código ni el cuerpo.

### Comandos útiles (Docker-Only)

```bash
# Levantar Gateway con toda la infraestructura
docker compose up -d --build gateway

# Verificar salud e infraestructura conectada
curl -s http://localhost:8000/health

# Correr suite de tests del Gateway (RBAC, logging, pooling, health)
docker compose --profile test run --rm test-runner pytest src/backend/tests/gateway -v

# Verificación E2E completa por el Gateway
bash scripts/e2e_checkout.sh
```
