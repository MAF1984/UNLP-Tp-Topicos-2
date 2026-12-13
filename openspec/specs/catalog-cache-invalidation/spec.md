# catalog-cache-invalidation Specification

## Purpose

Define cómo Catalog invalida su caché de lectura a partir de sus propios eventos de dominio: cola propia, efecto por tipo de evento, idempotencia, reintento con DLQ y el TTL como red de seguridad.

## Requirements

### Requirement: Cola propia de invalidación
Catalog SHALL declarar la cola quorum durable `catalog.cache-invalidation`, enlazada a `ticketera.events` con `catalog.event.#` y `catalog.section.#`, con colas de espera por intento (`.wait.1` a `.wait.4`) y DLQ (`.dlq`), y SHALL consumirla mientras `CATALOG_BACKGROUND_ENABLED` sea `true`.

#### Scenario: Topología declarada al arrancar
- **GIVEN** RabbitMQ disponible y `CATALOG_BACKGROUND_ENABLED=true`
- **WHEN** Catalog arranca
- **THEN** existen `catalog.cache-invalidation`, sus colas de espera `.wait.1` a `.wait.4` y `catalog.cache-invalidation.dlq`, y un mensaje con routing key `catalog.section.capacity_changed.v1` llega a la cola principal

### Requirement: Efecto de cada evento sobre la caché
Al procesar `catalog.event.published.v1`, `catalog.event.updated.v1` o `catalog.event.cancelled.v1`, Catalog SHALL borrar el detalle de ese evento e incrementar la versión del namespace de listados. Al procesar `catalog.section.capacity_changed.v1` SHALL borrar el detalle y no tocar los listados. Solo `cancelled` SHALL invalidar las grillas de asientos del evento.

#### Scenario: Título editado de un evento publicado
- **GIVEN** el detalle de un evento `PUBLISHED` y un listado que lo incluye, ambos en caché
- **WHEN** el owner cambia el título y se procesa `catalog.event.updated.v1`
- **THEN** el siguiente `GET /events/{event_id}` y el siguiente `GET /events` son `MISS` y muestran el título nuevo en menos de 5 s

#### Scenario: Cancelación invalida las grillas de asientos
- **GIVEN** la grilla de una sección de un evento `PUBLISHED` en caché
- **WHEN** se procesa `catalog.event.cancelled.v1` de ese evento
- **THEN** el siguiente `GET /events/{event_id}/sections/{section_id}/seats` responde HTTP 404 al visitante anónimo

#### Scenario: Otros eventos conservan las grillas
- **GIVEN** la grilla de una sección de un evento `PUBLISHED` en caché
- **WHEN** se procesan `catalog.event.updated.v1` y `catalog.section.capacity_changed.v1` de ese evento
- **THEN** la siguiente consulta de la grilla es `HIT` con los mismos asientos

#### Scenario: Cambio de capacidad de una zona
- **GIVEN** el detalle de un evento y un listado en caché
- **WHEN** se procesa `catalog.section.capacity_changed.v1` de ese evento
- **THEN** el detalle es `MISS` con la capacidad nueva y el listado sigue siendo `HIT`

### Requirement: Invalidación idempotente
Procesar varias veces el mismo mensaje SHALL dejar la caché en el mismo estado observable que procesarlo una vez; una entrega repetida no SHALL generar errores ni invalidar entradas de otros eventos.

#### Scenario: Entrega triple
- **GIVEN** un `catalog.event.updated.v1` con un `message_id` dado
- **WHEN** el broker lo entrega 3 veces
- **THEN** las tres entregas se confirman sin error y el detalle de ningún otro evento se borra

### Requirement: Fallos de invalidación con reintento y DLQ
Si no se puede aplicar una invalidación, Catalog SHALL reintentar con espera creciente hasta 5 intentos y luego enviar el mensaje a la DLQ con los headers `x-attempt` y `x-error` y un log de nivel `ERROR`. El TTL de las entradas SHALL acotar la desactualización mientras tanto.

#### Scenario: Caché caída durante la invalidación
- **GIVEN** `redis-cache` detenido y un `catalog.event.cancelled.v1` pendiente
- **WHEN** Catalog intenta procesarlo
- **THEN** el mensaje pasa a una cola de espera y se reintenta; al volver la caché el reintento aplica la invalidación

#### Scenario: Mensaje inválido
- **GIVEN** un mensaje de `catalog.event.#` sin `payload.event_id`
- **WHEN** Catalog lo consume en los 5 intentos
- **THEN** termina en `catalog.cache-invalidation.dlq` con `x-attempt = 5` y se registra un log `ERROR`
