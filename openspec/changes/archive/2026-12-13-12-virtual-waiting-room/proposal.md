# Proposal

## Why

La apertura de ventas de un evento masivo concentra una demanda muy superior a lo que Ticketing y PostgreSQL sostienen (ADR 012: 100 holds/s sostenidos con picos de 300/s, hasta 50.000 personas esperando). Hoy cualquier cliente autenticado puede llamar a `POST /holds` en cualquier momento: no hay cola, ni orden de llegada, ni límite de compradores simultáneos, y un pico degrada a todos los eventos. El enunciado pide encolar solicitudes, informar la posición, procesar en orden y aplicar *backpressure*, y el ADR 003 lo ubica en la Etapa III como un servicio aislado, Waiting Room.

El ADR 003 afirma que la API de compra "ya acepta un admission token opcional", pero verificado en el código y en `docs/api/ticketing.openapi.yaml` no existe: Ticketing solo valida el JWT del usuario. Este change construye las dos mitades (emisión en el Waiting Room y validación en Ticketing) y corrige esa premisa en el ADR.

## What Changes

- **Servicio Waiting Room** (hexagonal, FastAPI) y una instancia Redis dedicada **`redis-queue`** (sin evicción, con AOF), distinta de `redis` (sesiones) y de `redis-cache` (ADR 004). Una cola FIFO por evento (ZSET) con una sola posición por usuario autenticado.
- **API de la cola** para el cliente: entrar (`join`), consultar la posición y salir. Consultar la posición hace de *heartbeat*: sin señal durante 60 s se libera el lugar. Reconectar recupera la posición original porque se identifica por `sub`.
- **Controlador de admisión** (un ciclo por segundo, atómico y seguro con varias instancias): admite hasta N usuarios por segundo sin superar K compradores activos en checkout. Un cupo se libera al vencer el token de admisión o al llegar `ticketing.order.paid.v1` / `ticketing.order.failed.v1`.
- **Token de admisión** firmado (ES256 con clave propia del Waiting Room y JWKS), ligado al `sub` y al evento, con vida de 10 min. Ticketing lo valida **localmente** (firma, `exp`, `sub`, evento) sin llamar al Waiting Room.
- **Flag `requires_queue` en Catalog** (por defecto `false`), editable por el owner o el admin, que viaja de forma aditiva en `catalog.event.published.v1` y `catalog.event.updated.v1` (ADR 014) y que Ticketing y el Waiting Room proyectan. Solo los eventos con el flag exigen cola.
- **Control en Ticketing**: `POST /holds` de un evento con cola exige la cabecera `X-Admission-Token` válida; sin ella responde 403 `ADMISSION_REQUIRED`. Los eventos sin cola no cambian.
- **Gateway**: tres rutas del Waiting Room solo para el rol `client`, hacia un nuevo upstream; la cabecera del token ya se reenvía.
- ***Fail closed***: si `redis-queue` cae, el Waiting Room responde 503 solo para los eventos con cola; los demás eventos no se ven afectados y no hay riesgo de doble venta (la corrección vive en PostgreSQL, ADR 002).
- **Contratos y docs**: `docs/api/waiting-room.openapi.yaml` (nuevo), `docs/api/catalog.openapi.yaml`, `docs/api/ticketing.openapi.yaml`, ADR 003 rev. 3 (corrige la premisa del token opcional y registra qué se simplifica), nota en el ADR 014 (campo aditivo), ADR 001 y README.
- **Fuera de alcance**: UI de la sala de espera (change 13), notificaciones SSE y su *streaming* en el Gateway (la v1 usa *polling* con espera sugerida y *jitter*), CAPTCHA, orden aleatorio previo a la apertura, límite por IP en el borde, capacidad dinámica por señales de salud (p95, pool, *lag*) y el *stress test* de 10.000 usuarios (change 14).

## Capabilities

### New Capabilities
- `waiting-room-queue`: cola virtual FIFO por evento: entrar, posición, salir, *heartbeat*, una posición por usuario, límite de consultas y *fail closed*.
- `waiting-room-admission`: controlador de admisión con tasa N y tope de K compradores activos, token de admisión firmado con su JWKS y liberación de cupos.
- `ticketing-admission-control`: validación local del token en `POST /holds` de los eventos con cola, proyección de `requires_queue` y error 403 `ADMISSION_REQUIRED`.

### Modified Capabilities
- `catalog-events`: el evento tiene un flag `requires_queue` que el owner o el admin pueden definir.
- `catalog-event-relay`: los payloads de `published` y `updated` incluyen `requires_queue` (evolución aditiva del contrato v1).
- `gateway-rbac`: la tabla de rutas incorpora las tres rutas del Waiting Room, solo para `client`.

## Impact

- **Código**: nuevo `src/backend/waiting_room/` (dominio, aplicación, infraestructura, Dockerfile); `src/backend/catalog/` (migración `0004`, modelo, esquemas y payloads); `src/backend/ticketing/` (migración, proyección `event_sale`, validador del token, ruta de holds); `src/backend/gateway/` (`route_table.py` y upstream); `docker-compose.yml` (servicios `waiting-room` y `redis-queue`, variables `WR_*`); `pyproject.toml` (contratos `import-linter` del nuevo servicio) y CI.
- **Contratos**: OpenAPI del Waiting Room (nuevo), Catalog y Ticketing; payloads de los eventos de Catalog (aditivo, ADR 014).
- **Docs**: ADR 003 rev. 3, nota en ADR 014, ADR 001 y README de operación (variables `WR_*`, cómo ver la cola, *fail closed*).
- **Operación**: dos contenedores más (`waiting-room` y `redis-queue`) y un consumidor más de RabbitMQ; con `requires_queue = false` todo se comporta como hoy.
- **Bounded contexts**: el Waiting Room es dueño de la cola y de las admisiones; Catalog, de `requires_queue`; Ticketing, de la validación. No hay lecturas cruzadas de base de datos: la integración es por REST y eventos.
