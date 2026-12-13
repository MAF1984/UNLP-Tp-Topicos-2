# Design — 12-virtual-waiting-room

## Context

Ver `proposal.md` (Why). Estado verificado en el código de `Development`:

- **Compra.** `POST /holds` y `POST /orders` (solo rol `client`; JWT ES256 validado localmente por Ticketing con el JWKS de Identity; `Idempotency-Key` obligatoria en holds). `HoldService.create_hold` consulta `event_sale` (solo rechaza eventos cancelados), cotiza, reserva en PostgreSQL y guarda la respuesta idempotente en la misma transacción. El hold dura 10 min (+3 de extensión). Ticketing publica `ticketing.order.paid.v1` y `ticketing.order.failed.v1`; **no** publica eventos de hold liberado o expirado.
- **Sin cola.** No existe `requires_queue` en Catalog ni en `event_sale`, y no hay nada de "admission" en el código ni en los OpenAPI, aunque el ADR 003 diga que la API "ya acepta un admission token opcional". El Gateway tampoco tiene *rate limiting*.
- **Gateway.** La tabla de rutas hace match por orden de declaración con segmentos `{param}`; su proxy (`HttpxUpstreamProxy`) lee la respuesta completa (no hay *streaming*, así que SSE no pasa) y reenvía todas las cabeceras salvo *hop-by-hop* y `X-User-*`, por lo que `X-Admission-Token` ya llega a Ticketing.
- **Redis.** Hay `redis` (sesiones y estado, con volumen) y `redis-cache` (LRU, sin persistencia). El ADR 004 exige que la caché sea distinta de la del Waiting Room.
- **Servicios nuevos.** El change 08 (Recommendation) es el molde: servicio hexagonal con su Dockerfile, contratos `import-linter`, verificación local del JWT de Identity por JWKS, consumidor de RabbitMQ con cola propia enlazada a `catalog.event.#`.
- **ADR 003** define la solución completa (SSE, orden aleatorio previo a la apertura, CAPTCHA, capacidad dinámica). El plan de Mariano para el change 12 la acota a: "cola FIFO en `redis-queue`, emisión y validación de tokens de admisión firmados, *backpressure* y control en Gateway/Ticketing". Este design implementa ese núcleo y deja el resto como evolución documentada en el ADR 003 rev. 3.

## Goals / Non-Goals

**Goals:**
- Que un evento con cola solo pueda crear holds quien pasó por la fila, en orden de llegada y a una tasa acotada (N por segundo, K compradores simultáneos).
- Que Ticketing valide la admisión sin acoplarse al Waiting Room (token firmado, claves cacheadas).
- Aislar por evento y degradar *fail closed* solo para los eventos con cola, sin riesgo de doble venta.
- Que un evento sin `requires_queue` se comporte exactamente como hoy.

**Non-Goals:**
- UI (change 13), SSE y su *streaming* en el Gateway, CAPTCHA, orden aleatorio previo a la apertura, límite por IP en el borde, capacidad dinámica por señales de salud y el *stress test* de 10.000 usuarios (change 14).
- Proteger `POST /orders` con el token: la orden exige un hold existente (ver D6).

## Decisions

### D1. Waiting Room como servicio propio, con su Redis dedicado

Un servicio FastAPI hexagonal (`src/backend/waiting_room/`, puerto interno 8004) con su propia instancia `redis-queue`: `maxmemory-policy noeviction` y AOF `everysec`. Se descartan: usar `redis` (mezcla estado de sesiones con la cola y rompe el ADR 004) y `redis-cache` (con `allkeys-lru` podría expulsar posiciones de la cola, que no son recomputables). La persistencia AOF evita que un reinicio del contenedor descarte la fila (sería injusto para quien esperaba); si `redis-queue` cae se aplica *fail closed*.

**Capas.** `domain` (cola, posición, política de admisión, claims del token; sin frameworks), `application` (`QueueService`, `AdmissionController`, `OrderEventsHandler`, puertos `QueueStore`, `TokenSigner`, `EventDirectory`, `Clock`), `infrastructure` (adaptador Redis con scripts Lua, firmador ES256, verificador del JWT de Identity por JWKS, consumidor de RabbitMQ, rutas, métricas). Contratos `import-linter` iguales a los demás servicios.

### D2. Modelo de datos en Redis (por evento)

| Clave | Tipo | Contenido |
|---|---|---|
| `wr:{evt}:queue` | ZSET | miembro = `user_id`, score = número de orden (`INCR wr:{evt}:seq`) |
| `wr:{evt}:seen` | ZSET | miembro = `user_id`, score = último *heartbeat* (ms) |
| `wr:{evt}:active` | ZSET | miembro = `user_id`, score = vencimiento del token (ms) |
| `wr:{evt}:token:{user}` | STRING | token firmado, con TTL = vida restante |
| `wr:{evt}:rl:{user}` | STRING | límite de consultas (`SET NX PX 1000`) |
| `wr:event:{evt}` | HASH | proyección del evento: `requires_queue`, `status` |

Las llaves llevan `{evt}` como *hash tag* para que todas las operaciones de un evento sean atómicas con Lua (y compatibles con un Redis Cluster futuro). El orden es por contador y no por reloj, para que no haya empates ni dependa de la hora de cada instancia.

### D3. Entrar, consultar y salir

- **`join`**: script Lua atómico: si `user` ya está en `queue` devuelve su rango; si no, `INCR seq`, `ZADD queue NX`, `ZADD seen` y devuelve el rango. Es idempotente (una posición por usuario y evento).
- **`position`**: aplica el límite (`SET NX PX 1000`, 429 si ya existe), refresca `seen` y devuelve `ZRANK + 1` (WAITING) o el token si está en `active` (ADMITTED). `poll_after_ms` crece con la posición (de 2 s a 10 s) más *jitter* ±20 %. Fuera de la cola ni activo: 404 `NOT_IN_QUEUE`.
- **`leave`**: `ZREM` de `queue` y `seen`. No toca `active` (si ya fue admitido conserva su token hasta que venza).
- **Identidad**: la posición se liga al `sub` del JWT de Identity (validado localmente por JWKS, igual que Recommendation). Por eso una reconexión desde otro dispositivo recupera la posición y no hace falta un `queue_token` aparte (ver Decisiones a confirmar).

### D4. Controlador de admisión

Una tarea en segundo plano por instancia cada 1 s. Un único script Lua por evento hace todo atómico, incluida una ventana mínima entre ciclos (`cycle_ms`, 900 ms, guardada en `wr:{evt}:cycle`): si varias instancias lo llaman a la vez, solo una admite y las demás no hacen nada, así N vale por evento y no por instancia. El script:

1. quita de `queue` a quienes tienen `seen` anterior a 60 s;
2. quita de `active` a quienes vencieron;
3. `free = min(N, K - ZCARD active)`; si `free > 0`, mueve a los primeros `free` de `queue` hacia `active` con `score = ahora + 10 min` y firma sus tokens.

Los eventos a recorrer salen de un SET `wr:events` (con cola y `PUBLISHED`). N y K son globales por entorno (`WR_ADMIT_PER_SECOND`, `WR_MAX_ACTIVE`; por defecto 10 y 100). La capacidad dinámica por señales de salud queda para una evolución (el controlador recibe un puerto `CapacityPolicy`, hoy fijo).

### D5. Token de admisión

JWT ES256 (P-256) firmado con una clave propia del Waiting Room (`WR_SIGNING_KEY_PEM`, con `kid`, clave anterior opcional y `WR_ALLOW_EPHEMERAL_KEY` solo para desarrollo), el mismo patrón que `JWTKeyManager` de Identity. Claims: `iss = ticketera-waiting-room`, `aud = ticketera-admission`, `sub`, `evt`, `exp` (10 min), `jti`, `kid`. Se publica en `GET /.well-known/jwks.json`. Se eligió firma asimétrica sobre un secreto compartido (HMAC) para que Ticketing solo tenga la clave pública y no pueda emitir admisiones; el ADR 010 ya fija el patrón (claves por `kid`, tokens ligados al `sub`).

### D6. Control en Ticketing

`POST /holds` valida dentro de la acción idempotente (después de buscar la respuesta guardada, así un reintento posterior al vencimiento devuelve el 201 original):

1. lee `event_sale.requires_queue` (si es `false` o no hay proyección, sigue sin mirar el token);
2. verifica con `AdmissionTokenVerifier` (puerto; adaptador PyJWT con JWKS cacheado, 1 refresco ante `kid` desconocido): firma, `aud`, `iss`, `exp`, `sub == identity.user_id` y `evt == event_id`;
3. cualquier falla: 403 `ADMISSION_REQUIRED`; sin claves y sin poder obtenerlas: 503 `ADMISSION_UNAVAILABLE`.

**El token se exige en `POST /holds` y no en `POST /orders`.** La orden solo se crea sobre un hold existente y propio, así que ya está detrás de la admisión; exigirlo también allí rompería compras legítimas, porque el token vive 10 min y el hold hasta 13. El ADR 003 habla de "endpoints de compra"; esto se registra en la rev. 3.

### D7. `requires_queue` en Catalog y su proyección

Catalog agrega `requires_queue boolean NOT NULL DEFAULT false` (migración `0004`, expand-only), lo acepta en `POST` y `PATCH /events` (owner o admin) y lo incluye en las respuestas y en los payloads `published` y `updated` (cambio aditivo del contrato v1, ADR 014); editarlo en un evento publicado genera `updated` con `changed_fields = ["requires_queue"]`. Ticketing lo proyecta en `event_sale.requires_queue` (migración nueva, mismo handler idempotente del change 06). El Waiting Room lo proyecta en `wr:event:{evt}` con su propia cola `waiting-room.catalog-events` enlazada a `catalog.event.#`, igual que Recommendation.

**Alternativa descartada:** que el Waiting Room sea dueño de la activación (endpoint de administración) y avise a Ticketing por eventos. Obliga a un *outbox* en un servicio sin PostgreSQL y duplica la fuente de verdad del evento. Con el flag en Catalog la activación viaja por el relay que ya existe y el ADR 003 dice literalmente "flag `requires_queue` del evento".

### D8. Liberación de cupos

El controlador libera por vencimiento del token (K nunca queda ocupado más de 10 min). Además, el Waiting Room consume `ticketing.order.paid.v1` y `ticketing.order.failed.v1` (cola `waiting-room.ticketing-events`, DLQ y reintentos como el patrón de Ticketing) y hace `ZREM active` del usuario y evento, de forma idempotente. Como Ticketing no emite eventos de hold liberado o expirado, un comprador que abandona sigue ocupando su cupo hasta que vence el token; es una limitación aceptada de la v1.

### D9. Gateway y Compose

Tres rutas privadas solo `client` hacia el upstream `waiting-room` (variable `WAITING_ROOM_SERVICE_URL`). `GET /.well-known/jwks.json` del Waiting Room no se expone por el Gateway: Ticketing lo consulta por la red interna (`WR_JWKS_URL`). Compose suma `redis-queue` y `waiting-room` (puerto interno 8004, healthcheck, métricas `/metrics` para el stack del ADR 013) y las variables `WR_*`.

### D10. Observabilidad

Métricas Prometheus: `waiting_room_queue_length{event}`, `waiting_room_admitted_total`, `waiting_room_active{event}`, `waiting_room_abandoned_total`, `waiting_room_requests_total{route,status}`. Los logs usan el formato estructurado del ADR 005.

## Diagramas

**Entrar, esperar y ser admitido**

```mermaid
sequenceDiagram
    autonumber
    participant C as Cliente
    participant GW as Gateway
    participant WR as Waiting Room
    participant R as redis-queue
    participant AC as Controlador (1 s)

    C->>GW: POST /waiting-room/events/{id}/join (JWT)
    GW->>WR: join (JWT validado por JWKS de Identity)
    WR->>R: Lua: ZADD queue NX (score = INCR seq), ZADD seen
    WR-->>C: 200 WAITING position=40, poll_after_ms
    loop cada poll_after_ms con jitter
        C->>GW: GET /waiting-room/events/{id}/position
        GW->>WR: position
        WR->>R: SET NX PX 1000 (límite), ZADD seen, ZRANK
        WR-->>C: 200 WAITING position=n (o 429 si consulta demasiado seguido)
    end
    AC->>R: Lua: purgar ausentes (>60 s) y vencidos, free = min(N, K - active)
    AC->>R: mover primeros "free" de queue a active (exp = +10 min), firmar tokens
    C->>GW: GET /waiting-room/events/{id}/position
    WR->>R: usuario en active
    WR-->>C: 200 ADMITTED admission_token, expires_at
```

**Compra con token y liberación del cupo**

```mermaid
sequenceDiagram
    autonumber
    participant C as Cliente
    participant GW as Gateway
    participant T as Ticketing
    participant DB as PostgreSQL
    participant MQ as RabbitMQ
    participant WR as Waiting Room

    C->>GW: POST /holds + X-Admission-Token + Idempotency-Key
    GW->>T: reenvía JWT y token sin tocarlos
    T->>DB: respuesta idempotente guardada? (si existe, devuelve 201 original)
    T->>DB: event_sale.requires_queue?
    alt requires_queue = true
        T->>T: verifica firma (JWKS cacheado), aud, exp, sub y evt
        alt token inválido o ausente
            T-->>C: 403 ADMISSION_REQUIRED
        end
    end
    T->>DB: reserva inventario y guarda respuesta idempotente (misma transacción)
    T-->>C: 201 hold
    C->>GW: POST /orders (hold existente, sin token)
    T->>MQ: ticketing.order.paid.v1
    MQ->>WR: waiting-room.ticketing-events
    WR->>WR: ZREM active (usuario, evento): idempotente; libera un cupo
```

**Falla de redis-queue (fail closed)**

```mermaid
sequenceDiagram
    autonumber
    participant C as Cliente
    participant WR as Waiting Room
    participant R as redis-queue
    participant T as Ticketing

    C->>WR: join / position
    WR->>R: operación
    R--xWR: sin respuesta
    WR-->>C: 503 QUEUE_UNAVAILABLE (solo eventos con cola)
    Note over C,T: quien ya tiene token sigue comprando: Ticketing lo valida localmente.<br/>Los eventos sin cola no pasan por el Waiting Room.
```

## Risks / Trade-offs

- **[El ADR 003 no coincide con el código]** → se corrige en la rev. 3 (el token opcional no existía) y se registra qué se simplifica; no cambia el contrato para los eventos sin cola.
- **[Cupos que no se liberan por abandono]** → el tope K se libera por vencimiento (10 min); si resulta caro, Ticketing agrega eventos de hold liberado en un change posterior.
- **[Redis como punto único de la cola]** → AOF `everysec` (se puede perder hasta 1 s de ingresos si el contenedor muere) y *fail closed* documentado; las compras ya admitidas no se ven afectadas.
- **[Desfase de relojes en los tokens]** → `exp` con tolerancia de 30 s (*leeway*, igual que Identity). Los vencimientos del controlador usan el reloj de la instancia que ejecuta el ciclo (los contenedores comparten el reloj del host); un desfase mayor que la ventana de ciclo se corregiría pasando a `TIME` de Redis dentro del script.
- **[Polling en lugar de SSE]** → más solicitudes por usuario; se acotan con `poll_after_ms` creciente, *jitter* y el límite de 1 consulta por segundo. SSE exige un proxy con *streaming* en el Gateway (change posterior).
- **[Sin orden aleatorio previo a la apertura]** → el catálogo no tiene hora de apertura de ventas distinta de la publicación; quien llega primero queda primero.
- **[Bots]** → una posición por usuario autenticado y el límite de consultas no los eliminan; CAPTCHA y límites por IP quedan fuera.
- **[Tamaño de las proyecciones]** → `wr:event:{evt}` guarda solo el flag y el estado, no el evento completo.

## Migration Plan

1. Desplegar Catalog (migración `0004`) y Ticketing (migración y proyección) primero: con `requires_queue = false` por defecto nada cambia.
2. Levantar `redis-queue` y `waiting-room`; sumar las rutas al Gateway.
3. Activar `requires_queue` en el evento deseado (`PATCH /events/{id}`); el `updated` se proyecta en Ticketing y en el Waiting Room.
4. **Rollback:** poner `requires_queue = false` (Ticketing deja de exigir el token) o quitar las rutas del Gateway; las migraciones son *expand-only* y no hace falta bajarlas.

## Decisiones confirmadas

Las decisiones que estaban abiertas se confirmaron con Julián (valores por defecto):

1. **Flag:** `requires_queue` en Catalog, con proyección en Ticketing y en el Waiting Room (D7). Nota aditiva en el ADR 014.
2. **Token:** solo en `POST /holds` (D6). El ADR 003 rev. 3 registra la diferencia.
3. **Sin `queue_token`:** la posición se liga al `sub` del JWT.
4. **Alcance recortado:** *polling* en lugar de SSE, sin orden aleatorio previo, sin CAPTCHA, sin límite por IP y sin capacidad dinámica. El ADR 003 rev. 3 deja explícito cada recorte y su motivo.
5. **Liberación de cupos:** por vencimiento del token y por `order.paid` / `order.failed`; sin eventos de hold liberado.
6. **Valores por defecto:** N = 10 por segundo, K = 100 compradores activos, token de 10 min, ausencia de 60 s, una consulta por segundo.
7. **Persistencia:** `redis-queue` con AOF `everysec` y `noeviction`.
8. **Token de admisión:** ES256 con clave propia del Waiting Room y JWKS interno; audiencia `ticketera-admission`.
9. **Puerto y nombre:** `waiting-room` en el 8004; rutas bajo `/waiting-room/events/{event_id}`.
10. **Simulación:** 1.000 usuarios simulados aquí; los 10.000 del ADR 012 son del change 14.
