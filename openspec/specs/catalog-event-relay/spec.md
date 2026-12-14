# catalog-event-relay Specification

## Purpose

Publicación confiable y ordenada de eventos de dominio del catálogo (`catalog.event.*`, `catalog.section.*`) desde `catalog.outbox` hacia el exchange `ticketera.events` de RabbitMQ con *publisher confirms*, `mandatory=True` e invalidación reactiva.

## Requirements

### Requirement: Publicación del outbox de Catalog en RabbitMQ
Mientras `CATALOG_BACKGROUND_ENABLED` sea `true`, el servicio Catalog SHALL publicar cada fila pendiente de `catalog.outbox`, en orden de alta, en el exchange topic durable `ticketera.events` (`EVENTS_EXCHANGE`) con routing key igual al nombre del evento, mensaje persistente y *publisher confirm*, y marcarla como publicada solo tras la confirmación del broker.

#### Scenario: Evento publicado llega al broker
- **GIVEN** un evento `DRAFT` con una sección válida y `CATALOG_BACKGROUND_ENABLED=true`
- **WHEN** el owner invoca `POST /events/{event_id}/publish`
- **THEN** en menos de 5 s el exchange `ticketera.events` recibe un mensaje persistente con routing key `catalog.event.published.v1`
- **AND** la fila queda con `published_at` informado

#### Scenario: Reentrega por caída entre la publicación y la marca
- **GIVEN** el relay publicó un evento y el proceso murió antes de marcar `published_at`
- **WHEN** Catalog se reinicia
- **THEN** el evento se publica de nuevo con el mismo `message_id` (entrega *at-least-once*) y los consumidores lo deduplican

#### Scenario: Dos relays en paralelo
- **GIVEN** dos instancias de Catalog con filas pendientes
- **WHEN** ambas ejecutan el relay a la vez
- **THEN** cada fila se reclama con `FOR UPDATE SKIP LOCKED` y ninguna se publica dos veces por concurrencia

#### Scenario: Orden de publicación conservado
- **GIVEN** `capacity_changed` (seq 7) y `capacity_changed` (seq 8) pendientes para la misma sección y el broker rechaza el primero
- **WHEN** corre el relay
- **THEN** no publica el seq 8 antes que el 7; registra el intento y el error en el seq 7 y reintenta en la corrida siguiente

### Requirement: Envelope de los eventos de Catalog
Cada mensaje publicado por Catalog SHALL tener el envelope `{message_id, type, version, occurred_at, trace_id, aggregate_id, payload}` y el header `x-trace-id`, con `message_id` igual al `id` de la fila del outbox y `version` derivada del sufijo `.v<N>` del tipo.

#### Scenario: Envelope completo
- **GIVEN** una fila de `catalog.outbox` de tipo `catalog.section.capacity_changed.v1` con `trace_id` conocido
- **WHEN** el relay la publica
- **THEN** el cuerpo contiene los siete campos del envelope, `message_id` igual al `id` de la fila, `version = 1` y `aggregate_id` igual al `event_id`
- **AND** el header `x-trace-id` coincide con `trace_id`

#### Scenario: Fila sin trace_id
- **GIVEN** una fila de `catalog.outbox` con `trace_id` nulo
- **WHEN** el relay la publica
- **THEN** el envelope lleva un `trace_id` generado de 32 caracteres hexadecimales

### Requirement: Degradación controlada si RabbitMQ no está disponible
Si RabbitMQ no está disponible, el servicio Catalog SHALL seguir atendiendo sus endpoints HTTP con normalidad, conservar los eventos en `catalog.outbox` sin perderlos y reintentar la conexión cada 5 s sin terminar el proceso; al recuperarse el broker SHALL publicar los pendientes en orden.

#### Scenario: Publicar con el broker caído
- **GIVEN** RabbitMQ detenido y Catalog en ejecución
- **WHEN** el owner invoca `POST /events/{event_id}/publish`
- **THEN** Catalog responde HTTP 200 y la fila de `catalog.outbox` queda con `published_at` nulo
- **AND** `GET /health` de Catalog sigue respondiendo 200

#### Scenario: Recuperación del broker
- **GIVEN** tres eventos pendientes en `catalog.outbox` y RabbitMQ recién reiniciado
- **WHEN** el relay logra reconectar
- **THEN** publica los tres en orden de alta y los marca como publicados

#### Scenario: Relay desactivado
- **GIVEN** `CATALOG_BACKGROUND_ENABLED` ausente o distinto de `true`
- **WHEN** Catalog arranca
- **THEN** no abre conexión con RabbitMQ y los eventos permanecen en el outbox

### Requirement: Contrato de catalog.event.published.v1
El payload de `catalog.event.published.v1` SHALL incluir `event_id`, `title`, `description`, `category`, `owner_id`, `participants[{name, role}]`, `starts_at` (UTC), `venue_city`, `requires_queue`, `status = "PUBLISHED"`, `published_at` y `sections[]`, donde cada sección lleva `section_id`, `name`, `section_type`, `price_cents`, `currency`, `capacity` y `max_per_order`, y las `NUMBERED` además `seats[{seat_id, row, number}]`.

#### Scenario: Payload de publicación completo
- **GIVEN** un evento con título "Rock Fest", categoría `MUSIC`, dos participantes, `requires_queue = true`, una sección `NUMBERED` de 3 asientos y una `GENERAL` de capacidad 500
- **WHEN** el owner lo publica
- **THEN** el mensaje contiene `title`, `description`, `category`, `owner_id`, `participants` (2 elementos con `name` y `role`), `starts_at`, `venue_city`, `requires_queue = true`, `status = "PUBLISHED"` y `sections` con 2 elementos
- **AND** la sección `NUMBERED` trae exactamente 3 `seats` con `seat_id`, `row` y `number`, y la `GENERAL` no trae `seats`

#### Scenario: Campo requerido faltante
- **GIVEN** un mensaje `catalog.event.published.v1` sin `owner_id`
- **WHEN** se valida contra el esquema de contrato
- **THEN** la validación falla indicando el campo faltante

#### Scenario: Tamaño con el máximo de asientos
- **GIVEN** un evento con 4 secciones `NUMBERED` de 5000 asientos cada una
- **WHEN** se serializa el payload de `catalog.event.published.v1`
- **THEN** su tamaño es menor que 2 MiB y el relay lo publica con confirmación del broker

#### Scenario: Consumidor que no conoce el campo
- **GIVEN** un consumidor anterior a este cambio
- **WHEN** recibe un `published` con `requires_queue`
- **THEN** ignora el campo desconocido y procesa el resto, como exige la evolución aditiva de v1

### Requirement: Contrato de catalog.event.cancelled.v1
El payload de `catalog.event.cancelled.v1` SHALL incluir `event_id`, `title`, `category`, `owner_id`, `participants[{name, role}]`, `starts_at` (UTC), `status = "CANCELLED"`, `previous_status` y `cancelled_at`.

#### Scenario: Payload de cancelación completo
- **GIVEN** un evento `PUBLISHED`
- **WHEN** el owner lo cancela
- **THEN** el mensaje contiene `event_id`, `title`, `category`, `owner_id`, `participants`, `starts_at`, `status = "CANCELLED"`, `previous_status = "PUBLISHED"` y `cancelled_at`

### Requirement: Contrato de catalog.event.updated.v1 y catalog.section.capacity_changed.v1
El payload de `catalog.event.updated.v1` SHALL incluir `event_id`, `title`, `description`, `category`, `owner_id`, `participants`, `starts_at`, `venue_city`, `requires_queue`, `status` y `changed_fields[]`; el de `catalog.section.capacity_changed.v1` SHALL incluir `event_id`, `section_id`, `previous_capacity` y `new_capacity`.

#### Scenario: Cambio de capacidad
- **GIVEN** una sección `GENERAL` publicada con `capacity = 500`
- **WHEN** el owner la cambia a 650
- **THEN** el mensaje contiene `event_id`, `section_id`, `previous_capacity = 500` y `new_capacity = 650`

#### Scenario: Snapshot con el flag
- **GIVEN** un evento publicado al que el owner le activa `requires_queue`
- **WHEN** se registra `catalog.event.updated.v1`
- **THEN** el payload trae `requires_queue = true` junto con el resto del snapshot

### Requirement: Evolución aditiva del contrato v1
Los cambios del contrato dentro de `v1` SHALL ser solo aditivos (campos nuevos opcionales) y los consumidores SHALL ignorar los campos que no conocen; un cambio incompatible SHALL exigir un nuevo sufijo `.v2` publicado en paralelo.

#### Scenario: Campo adicional desconocido
- **GIVEN** un mensaje `catalog.event.published.v1` con un campo adicional no definido
- **WHEN** lo consume Ticketing
- **THEN** lo ignora y procesa el resto del payload

### Requirement: Topología de Catalog en el broker
El servicio Catalog SHALL declarar al arrancar, de forma idempotente, el exchange topic durable `ticketera.events` y SHALL publicar con `mandatory=True` (ver el requisito de mensajes no ruteables).

#### Scenario: Arranque repetido
- **GIVEN** el exchange `ticketera.events` ya declarado por Ticketing o Payments con los mismos argumentos
- **WHEN** Catalog arranca
- **THEN** la declaración no falla y no altera colas ni bindings existentes

### Requirement: Mensajes no ruteables no se marcan como publicados
El relay de Catalog SHALL publicar con `mandatory=True` y publisher confirms; si el broker devuelve el mensaje como no ruteable (ninguna cola enlazada a la routing key), el relay SHALL tratarlo como una falla de publicación: no marcar `published_at`, incrementar `attempts`, guardar `last_error` con el motivo `UNROUTABLE`, conservar el orden y reintentar en la corrida siguiente con la misma cadencia que el resto de las fallas de publicación.

#### Scenario: Ninguna cola enlazada
- **GIVEN** ninguna cola enlazada a `catalog.event.published.v1` y una fila pendiente de ese tipo
- **WHEN** el relay publica la fila
- **THEN** el broker la devuelve como no ruteable, `published_at` sigue nulo, `attempts` aumenta en 1 y `last_error` contiene `UNROUTABLE`
- **AND** se registra un log de nivel `WARNING` con el `message_id` y el tipo

#### Scenario: La cola aparece después
- **GIVEN** una fila pendiente con `attempts = 3` por no ruteable
- **WHEN** Ticketing declara `ticketing.catalog-events` con su binding y corre el relay
- **THEN** el relay la publica con confirmación, marca `published_at` y no pierde el evento

#### Scenario: Un evento no ruteable bloquea a los siguientes
- **GIVEN** una fila `catalog.event.published.v1` no ruteable (seq 7) y una `catalog.section.capacity_changed.v1` ruteable (seq 8)
- **WHEN** corre el relay
- **THEN** no publica el seq 8 antes que el 7 y ambos quedan pendientes hasta que el 7 sea ruteable
