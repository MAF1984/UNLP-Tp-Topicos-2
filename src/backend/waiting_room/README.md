# Waiting Room Service (`waiting_room_app`)

Microservicio de **Sala de Espera Virtual FIFO y Control de Admisión** para eventos masivos de ByteTicket. Absorbe picos súbitos de demanda (como la apertura de un recital con miles de usuarios simultáneos) sin saturar la base de datos de `ticketing`: ordena a los compradores en una cola FIFO estricta en **Redis dedicado (`redis-queue`)** mediante **scripts Lua atómicos**, dosifica el ingreso a una tasa controlada (`N` admisiones/segundo, tope `K` compradores activos) y emite **tokens de admisión JWT `ES256`** verificables localmente por `ticketing`.

| Atributo | Valor |
| :--- | :--- |
| **Puerto interno (Docker)** | `8004` *(solo accesible en red interna por `gateway` y por `ticketing` para JWKS)* |
| **Persistencia / Estado** | **Sin PostgreSQL** — estado 100% en Redis 7 dedicado (`redis-queue`, `noeviction` + AOF `everysec`) |
| **Mensajería** | RabbitMQ — **consume** `waiting-room.catalog-events` y `waiting-room.ticketing-events` (colas quorum + wait + DLQ) |
| **Contrato OpenAPI** | [`docs/api/waiting-room.openapi.yaml`](../../../docs/api/waiting-room.openapi.yaml) |
| **ADRs relacionados** | [ADR 001](../../../docs/adr/001-Arquitectura%20base%20de%20microservicios.md) · [ADR 003 rev. 3](../../../docs/adr/003-Sala%20de%20espera%20virtual%20para%20eventos%20masivos.md) · [ADR 010](../../../docs/adr/010-Autenticación%20y%20autorización.md) · [ADR 012](../../../docs/adr/012-Requisitos%20no%20funcionales%20cuantificados.md) · [ADR 013](../../../docs/adr/013-Stack%20de%20agregación%20de%20logs,%20métricas%20y%20dashboard%20de%20observabilidad.md) |
| **Specs OpenSpec** | [`waiting-room-queue`](../../../openspec/specs/waiting-room-queue/spec.md) · [`waiting-room-admission`](../../../openspec/specs/waiting-room-admission/spec.md) · [`ticketing-admission-control`](../../../openspec/specs/ticketing-admission-control/spec.md) |

---

## 1. ¿Qué hace este servicio?

- **Cola FIFO estricta y atómica en Redis (0 inversiones de orden):** todas las operaciones críticas (`join`, `poll`, `admit`, `release`, `upsert`) corren como **scripts Lua atómicos** (`redis_store.py`) con *hash tags* `wr:{<event_id>}:*`. Múltiples instancias del servicio pueden compartir `redis-queue` sin condiciones de carrera ni sobreadmisión.
- **Instancia Redis aislada con `noeviction` + AOF:** la cola vive en `redis-queue` (separado del `redis` de sesiones y del `redis-cache` LRU). Como una posición en la fila no puede recomputarse si se expulsa, se usa política `noeviction` y persistencia AOF cada segundo.
- **Control de presencia (*heartbeat*) y límite de polling:** cada `GET /position` actualiza el *timestamp* de presencia del usuario. Si el cliente deja de consultar por `WR_PRESENCE_TIMEOUT_S` (`60 s`), el loop de admisión lo expulsa automáticamente para no bloquear la fila. Si consulta demasiado rápido, responde `429` con `Retry-After`.
- **Dosificación (`N` y `K`) y liberación reactiva de cupos:** un worker en segundo plano (`AdmissionLoop` + `AdmissionController`) admite hasta `N` (`WR_ADMIT_PER_SECOND=10`) usuarios/segundo respetando el techo de `K` (`WR_MAX_ACTIVE=100`) compradores activos simultáneos. Un cupo activo se libera **inmediatamente** cuando `ticketing` publica `ticketing.order.paid.v1` o `ticketing.order.failed.v1`, o al vencer el TTL del token (`10 min`).
- **Tokens de admisión asimétricos `ES256` (`AdmissionTokenSigner`):** firma un JWT con clave propia (`iss=ticketera-waiting-room`, `aud=ticketera-admission`, `sub=user_id`, `evt=event_id`, `exp`, `jti`) y expone sus claves públicas en `GET /.well-known/jwks.json`. Ticketing solo conoce la clave pública: puede validar admisiones localmente sin llamar al Waiting Room y nunca puede falsificarlas.
- **Política *Fail Closed* acotada:** si `redis-queue` cae, `join` y `position` responden `503 QUEUE_UNAVAILABLE` únicamente para eventos con cola; quienes ya obtuvieron su token siguen comprando y los eventos sin cola (`requires_queue = false`) no se ven afectados.

---

## 2. Arquitectura Interna y Contexto

```mermaid
flowchart LR
    GW["API Gateway (:8000)"] -->|"POST /join · GET/DELETE /position"| API
    TCK["Ticketing (:8000)"] -.->|"GET /.well-known/jwks.json<br/>(verifica X-Admission-Token)"| API
    RMQ(("RabbitMQ<br/>ticketera.events")) -->|"catalog.event.#<br/>order.paid / order.failed"| MSG

    subgraph WR["Waiting Room Service (:8004)"]
        API["Infrastructure / API<br/>routes/queue.py · auth.py<br/>/.well-known/jwks.json · /metrics"]
        APP["Application<br/>QueueService · AdmissionController<br/>CatalogEventsHandler · OrderEventsHandler"]
        DOM["Domain<br/>EventInfo · PositionView · Policy · Errors"]
        LOOP["Background<br/>AdmissionLoop (N/s, máx K)"]
        SIGN["Security<br/>AdmissionTokenSigner (ES256)<br/>IdentityJWKSVerifier"]
        STORE["Redis Adapters (Lua atómico)<br/>RedisQueueStore · RedisEventDirectory"]
        MSG["MessagingWorkers<br/>2 Quorum Consumers + Wait + DLQ"]

        API --> APP
        LOOP --> APP
        MSG --> APP
        APP --> DOM
        APP --> SIGN
        APP --> STORE
    end

    STORE --> RQ[("redis-queue<br/>Redis 7 · AOF + noeviction")]
    SIGN -.->|"JWKS auth"| ID["Identity (:8001)"]

    classDef edge fill:#1e3a8a,stroke:#60a5fa,color:#ffffff
    classDef app fill:#134e4a,stroke:#2dd4bf,color:#f0fdfa
    classDef dom fill:#4c1d95,stroke:#a78bfa,color:#f5f3ff
    classDef sec fill:#78350f,stroke:#fbbf24,color:#fffbeb
    classDef adp fill:#1e293b,stroke:#94a3b8,color:#f1f5f9
    classDef redis fill:#7f1d1d,stroke:#f87171,color:#fef2f2
    classDef mq fill:#7c2d12,stroke:#fb923c,color:#fff7ed

    class GW,TCK,API edge
    class APP,LOOP app
    class DOM dom
    class SIGN,ID sec
    class STORE,MSG adp
    class RQ redis
    class RMQ mq
    style WR fill:transparent,stroke:#f59e0b,stroke-width:2px
```

---

## 3. Flujos Principales de Funcionamiento

### 3.1. Ciclo completo: ingreso a cola, polling, admisión y compra en Ticketing

```mermaid
sequenceDiagram
    actor C as Cliente (JWT client)
    participant WR as Waiting Room (:8004)
    participant RQ as redis-queue (Lua)
    participant LOOP as AdmissionLoop
    participant TCK as Ticketing (:8000)
    participant RMQ as RabbitMQ

    rect rgba(59, 130, 246, 0.12)
    C->>WR: POST /waiting-room/events/{id}/join
    WR->>RQ: Script Lua _JOIN (asigna seq monotónico en ZSET queue + seen)
    RQ-->>WR: WAITING (position=42, ahead=41)
    WR-->>C: 200 OK {status: WAITING, position: 42, ahead: 41, poll_after_ms}

    loop Polling con heartbeat (respeta poll_after_ms)
        C->>WR: GET /waiting-room/events/{id}/position
        WR->>RQ: Script Lua _POLL (actualiza seen; si excede tasa -> 429 Retry-After)
        WR-->>C: 200 OK {status: WAITING, position, ahead}
    end
    end

    rect rgba(245, 158, 11, 0.12)
    Note over LOOP,RQ: Cada ciclo: purga ausentes (>60s) y vencidos, admite hasta min(N, K - activos)
    LOOP->>RQ: Script Lua _ADMIT (mueve de queue a active con expires_at)
    LOOP->>WR: Firma JWT ES256 (sub, evt, exp) y guarda en wr:{id}:tok:{user}

    C->>WR: GET /waiting-room/events/{id}/position
    WR-->>C: 200 OK {status: ADMITTED, admission_token, expires_at}
    end

    rect rgba(16, 185, 129, 0.12)
    C->>TCK: POST /holds + Header X-Admission-Token: <admission_token>
    TCK->>TCK: Verifica firma ES256 contra JWKS de Waiting Room (sub == user, evt == event)
    TCK-->>C: 201 Created (hold creado)

    Note over TCK,WR: Al pagar o fallar la orden, Ticketing libera el cupo en Waiting Room
    TCK->>RMQ: ticketing.order.paid.v1 (o failed.v1)
    RMQ->>WR: Consume waiting-room.ticketing-events
    WR->>RQ: Script Lua _RELEASE (ZREM active + DEL tok)
    end
```

---

## 4. API HTTP y Control de Acceso

Contrato formal completo en [`docs/api/waiting-room.openapi.yaml`](../../../docs/api/waiting-room.openapi.yaml).

| Método y Ruta | Acceso | Descripción | Respuestas clave |
| :--- | :---: | :--- | :--- |
| `POST /waiting-room/events/{event_id}/join` | `client` | Encola al cliente de forma idempotente (o devuelve su estado/token si ya fue admitido) | `200`, `400 QUEUE_NOT_REQUIRED`, `404`, `503 QUEUE_UNAVAILABLE` |
| `GET /waiting-room/events/{event_id}/position` | `client` | Consulta posición actual (o entrega `admission_token` si fue admitido) y renueva *heartbeat* | `200`, `404 NOT_IN_QUEUE`, `429` (`Retry-After`), `503` |
| `DELETE /waiting-room/events/{event_id}/position` | `client` | Abandona voluntariamente la fila liberando la posición | `204`, `503` |
| `GET /.well-known/jwks.json` | Interna (`ticketing`) | Expone las claves públicas `ES256` de los tokens de admisión | `200` |
| `GET /health` | Interna | Reporta `ok` o `degraded` según ping a `redis-queue` | `200` |
| `GET /metrics` | Interna | Métricas Prometheus (`:8004` interno) | `200` |

---

## 5. Modelo de Estado en `redis-queue` y Eventos (RabbitMQ)

### 5.1. Estructuras de claves en `redis-queue`

| Patrón de clave | Tipo Redis | Propósito |
| :--- | :---: | :--- |
| `wr:events` | `SET` | IDs de eventos `PUBLISHED` con `requires_queue = true` que procesa `AdmissionLoop` |
| `wr:event:<event_id>` | `HASH` | Proyección del evento (`version`, `requires_queue`, `status`) actualizada por `_UPSERT` (ignora versiones viejas) |
| `wr:{<event_id>}:seq` | `STRING` (contador) | Secuencia monotónica (`INCR`) que garantiza orden FIFO estricto |
| `wr:{<event_id>}:queue` | `ZSET` | Usuarios en espera ordenados por `seq` |
| `wr:{<event_id>}:seen` | `ZSET` | Último *heartbeat* (`now_ms`) de cada usuario en espera |
| `wr:{<event_id>}:active` | `ZSET` | Usuarios admitidos con su `expires_at_ms` como score |
| `wr:{<event_id>}:tok:<user_id>` | `STRING` (TTL) | Token de admisión firmado (idempotente por usuario y evento) |
| `wr:{<event_id>}:poll:<user_id>` | `STRING` (TTL) | Control de cadencia mínima de polling (`429 Retry-After`) |
| `wr:{<event_id>}:cycle` | `STRING` (TTL) | Coordinación de ventana del ciclo de admisión entre réplicas |

### 5.2. Eventos consumidos en `ticketera.events` (2 colas quorum + wait + DLQ)

| Cola | Bindings | Efecto |
| :--- | :--- | :--- |
| `waiting-room.catalog-events` | `catalog.event.#` (`published`, `updated`, `cancelled`) | Actualiza `wr:event:<id>` y agrega/quita el evento de `wr:events` según `requires_queue` y `status` |
| `waiting-room.ticketing-events` | `ticketing.order.paid.v1`, `ticketing.order.failed.v1` | Ejecuta `_RELEASE` para liberar el cupo activo del comprador y admitir al siguiente en la fila |

---

## 6. Integraciones y Relaciones con el Ecosistema

| Relación | Servicio | Protocolo | Propósito |
| :--- | :--- | :---: | :--- |
| **Consumido por** | `gateway` | HTTP | Proxy de `/waiting-room/events/{id}/*` solo para rol `client` |
| **Consumido por** | `ticketing` | HTTP (`GET /.well-known/jwks.json`) | Obtiene claves públicas `ES256` para verificar `X-Admission-Token` en `POST /holds` |
| **Verifica identidad con** | `identity` | HTTP (`GET /.well-known/jwks.json`) | Valida JWT de usuario `client` (defensa en profundidad) |
| **Consume eventos de** | `catalog` y `ticketing` | RabbitMQ (`ticketera.events`) | Activación de cola por evento y liberación de cupos al cerrar órdenes |
| **Depende de** | `redis-queue`, `rabbitmq` | TCP | Estado FIFO atómico persistente y bus de eventos |

---

## 7. Configuración, Observabilidad y Comandos Docker

| Variable | Por defecto (Compose) | Efecto |
| :--- | :-: | :--- |
| `PORT` | `8004` | Puerto interno del servicio |
| `WR_REDIS_URL` | `redis://redis-queue:6379/0` | Instancia Redis exclusiva de colas (`noeviction` + AOF) |
| `WR_ADMIT_PER_SECOND` | `10` | `N`: máximo de usuarios admitidos por segundo por evento |
| `WR_MAX_ACTIVE` | `100` | `K`: techo de compradores activos simultáneos por evento |
| `WR_TOKEN_TTL_S` | `600` | Duración del token de admisión (10 minutos) |
| `WR_PRESENCE_TIMEOUT_S` | `60` | Tiempo sin polling antes de expulsar al usuario de la cola |
| `WR_SIGNING_KEY_PEM` / `WR_SIGNING_KEY_ID` | vacío / `wr-key-1` | Clave privada `ES256` para firmar tokens de admisión |
| `WR_ALLOW_EPHEMERAL_KEY` | `true` (dev) | Permite generar clave efímera si no se proveyó PEM |
| `QUEUE_MAXMEMORY` (`redis-queue`) | `256mb` | Límite de memoria de la instancia Redis de colas |

### Observabilidad y comandos

- **Métricas Prometheus (`GET /metrics`):** `waiting_room_queue_length`, `waiting_room_active`, `waiting_room_admitted_total` y métricas HTTP estándar.
- **Logs JSON:** incluyen `service="waiting-room"`, `trace_id`, `request_id` y eventos del loop de admisión.

```bash
# Levantar Waiting Room y su Redis dedicado
docker compose up -d --build redis-queue rabbitmq waiting-room gateway

# Prueba E2E de apertura masiva (1.000 usuarios por defecto) y degradación fail-closed
bash scripts/e2e_waiting_room.sh

# Suite de tests de Waiting Room (cola Lua, admisión, JWKS, contratos, consumidores)
docker compose --profile test run --rm test-runner pytest src/backend/tests/waiting_room -v

# Inspeccionar cola activa en redis-queue
docker compose exec redis-queue redis-cli --scan --pattern 'wr:*'
```
