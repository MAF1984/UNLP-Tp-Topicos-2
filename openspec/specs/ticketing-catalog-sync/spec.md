# ticketing-catalog-sync Specification

## Purpose

Proyección local idempotente del catálogo y sus secciones en el esquema `ticketing` mediante consumo de la cola quorum `ticketing.catalog-events` (`catalog.event.#`, `catalog.section.#`) con capa anticorrupción, reintentos y DLQ.

## Requirements

### Requirement: Cola propia de Ticketing para los eventos de Catalog
El servicio Ticketing SHALL declarar la cola quorum durable `ticketing.catalog-events`, enlazada a `ticketera.events` con las routing keys `catalog.event.#` y `catalog.section.#`, junto con sus colas de espera por intento (`.wait.1` a `.wait.4`) y su DLQ (`.dlq`), y SHALL consumirla mientras `TICKETING_BACKGROUND_ENABLED` sea `true`.

#### Scenario: Topología declarada al arrancar
- **GIVEN** RabbitMQ disponible y `TICKETING_BACKGROUND_ENABLED=true`
- **WHEN** Ticketing arranca
- **THEN** existen `ticketing.catalog-events`, `ticketing.catalog-events.wait.1` a `.wait.4` y `ticketing.catalog-events.dlq`
- **AND** un mensaje con routing key `catalog.section.capacity_changed.v1` llega a `ticketing.catalog-events`

### Requirement: Consumo idempotente de eventos de Catalog
El servicio Ticketing SHALL aplicar el efecto de cada evento de Catalog una sola vez, registrando `(message_id, consumer)` en su inbox dentro de la misma transacción que el efecto; un `message_id` repetido SHALL no producir efecto alguno.

#### Scenario: Publicación entregada tres veces
- **GIVEN** un `catalog.event.published.v1` con un `message_id` dado
- **WHEN** el broker lo entrega 3 veces
- **THEN** existe una sola fila de `event_sale`, `inventory_section` por sección y `seat` por asiento, y una sola fila de inbox para ese `message_id`

#### Scenario: Fallo del efecto deshace el inbox
- **GIVEN** un `catalog.event.published.v1` cuyo efecto falla a mitad de la transacción
- **WHEN** el consumidor procesa el mensaje
- **THEN** no queda fila de inbox ni inventario parcial, y la reentrega vuelve a intentar el efecto completo

### Requirement: Proyección del inventario al publicar un evento
Cuando Ticketing recibe `catalog.event.published.v1`, SHALL materializar en su esquema `ticketing` un `event_sale` `ON_SALE`, un `inventory_section` por sección (`type` desde `section_type`, `price_minor` desde `price_cents`), un `seat` por asiento `NUMBERED` y un `zone_inventory` con `capacity = available` por sección `GENERAL` (`zone_id` = `section_id`), sin acceder al esquema `catalog`.

#### Scenario: Evento mixto publicado
- **GIVEN** un `catalog.event.published.v1` con una sección `NUMBERED` de 4 asientos y una `GENERAL` de capacidad 500
- **WHEN** Ticketing lo consume
- **THEN** existen 2 filas de `inventory_section` del evento, 4 filas de `seat` con los mismos `seat_id`, `row` y `number` del mensaje, y una fila de `zone_inventory` con `capacity = 500` y `available = 500`
- **AND** `event_sale` queda `ON_SALE`

#### Scenario: Evento con 5000 asientos por sección
- **GIVEN** un `catalog.event.published.v1` con una sección `NUMBERED` de 5000 asientos
- **WHEN** Ticketing lo consume
- **THEN** las 5000 filas de `seat` se insertan en una sola transacción con inserción por lotes y la compra de uno de esos asientos es posible al terminar

#### Scenario: Compra posible sin siembra manual
- **GIVEN** Catalog y Ticketing recién levantados sin ejecutar ningún script de siembra
- **WHEN** un owner publica un evento y un cliente envía `POST /holds` sobre uno de sus asientos tras recibirse el evento
- **THEN** Ticketing responde 201

### Requirement: Cancelación del evento detiene la venta
Cuando Ticketing recibe `catalog.event.cancelled.v1`, SHALL marcar el `event_sale` del evento como `CANCELLED` sin borrar inventario, holds, órdenes ni tickets existentes; los holds vigentes siguen su ciclo normal de expiración.

#### Scenario: Cancelación de un evento en venta
- **GIVEN** un evento `ON_SALE` con un hold `HELD` de un cliente
- **WHEN** Ticketing consume `catalog.event.cancelled.v1`
- **THEN** `event_sale` queda `CANCELLED`, el hold sigue `HELD` hasta su vencimiento y las órdenes `PAID` no cambian

#### Scenario: Cancelación de un evento nunca proyectado
- **GIVEN** que Ticketing no tiene `event_sale` para el evento
- **WHEN** consume `catalog.event.cancelled.v1`
- **THEN** crea `event_sale` en `CANCELLED` sin inventario y no falla

### Requirement: Ajuste de capacidad de una zona
Cuando Ticketing recibe `catalog.section.capacity_changed.v1`, SHALL fijar `zone_inventory.capacity = new_capacity` y recalcular `available = capacity - (held + sold)` en una sola sentencia, preservando el invariante `capacity = available + held + sold`. Si `new_capacity` fuera menor que `held + sold`, SHALL fijar `capacity = held + sold` y `available = 0`, y registrar un log de nivel `WARNING` con `event_id`, `section_id`, `new_capacity` y `held + sold`.

#### Scenario: Aumento de capacidad
- **GIVEN** una zona con `capacity = 500`, `available = 120`
- **WHEN** Ticketing consume `capacity_changed` con `new_capacity = 650`
- **THEN** la zona queda con `capacity = 650` y `available = 270`

#### Scenario: Reducción por debajo de lo retenido y vendido
- **GIVEN** una zona con `capacity = 500`, `held = 30`, `sold = 400`, `available = 70`
- **WHEN** Ticketing consume `capacity_changed` con `new_capacity = 300`
- **THEN** la zona queda con `capacity = 430` y `available = 0`, y se registra un log `WARNING`

#### Scenario: Capacidad cambiada antes de que llegue la publicación
- **GIVEN** que `catalog.section.capacity_changed.v1` llega antes que `catalog.event.published.v1` del mismo evento
- **WHEN** Ticketing lo procesa
- **THEN** el consumo falla de forma transitoria, el mensaje pasa a una cola de espera con backoff y se reintenta
- **AND** una vez proyectada la publicación el reintento aplica el ajuste

### Requirement: Eventos obsoletos o fuera de orden
Ticketing SHALL conservar en `event_sale` el `occurred_at` del último evento aplicado y SHALL ignorar, sin error, todo evento de estado (`published`, `cancelled`) cuyo `occurred_at` sea anterior al guardado, de modo que una reentrega demorada nunca reabra la venta de un evento cancelado.

#### Scenario: Publicación demorada tras la cancelación
- **GIVEN** un `event_sale` en `CANCELLED` con `occurred_at = T2`
- **WHEN** llega `catalog.event.published.v1` del mismo evento con `occurred_at = T1 < T2`
- **THEN** Ticketing registra el mensaje en el inbox, no modifica `event_sale` ni crea inventario y no reintenta

### Requirement: Reintento con backoff y DLQ
Si el consumo de un evento de Catalog falla, Ticketing SHALL reenviarlo a la cola de espera del intento con backoff exponencial y jitter (base 1 s, máximo 5 intentos) y, agotados los intentos, SHALL enviarlo a `ticketing.catalog-events.dlq` con los headers `x-attempt` y `x-error` y un log de nivel `ERROR`. El mensaje original SHALL confirmarse (ack) solo después de procesarse o de reenviarse con confirmación.

#### Scenario: Mensaje con payload inválido
- **GIVEN** un `catalog.event.published.v1` sin la lista `sections`
- **WHEN** Ticketing lo consume en los 5 intentos
- **THEN** el mensaje termina en `ticketing.catalog-events.dlq` con `x-attempt = 5` y se registra un log `ERROR`

### Requirement: Eventos de actualización sin efecto en Ticketing
Cuando Ticketing recibe `catalog.event.updated.v1`, SHALL registrar el mensaje en el inbox y confirmarlo sin modificar su proyección, porque no replica los metadatos descriptivos del evento.

#### Scenario: Actualización de título
- **GIVEN** un `event_sale` `ON_SALE`
- **WHEN** Ticketing consume `catalog.event.updated.v1` con un nuevo `title`
- **THEN** el mensaje se confirma, queda registrado en el inbox y ninguna tabla de venta cambia

### Requirement: Retiro de la siembra manual
El repositorio SHALL no incluir `catalog_seed_fake`, `scripts/seed_catalog.py` ni el JSON de ejemplo del D3 de `03-ticketing-checkout`; el entorno local y los tests de extremo a extremo SHALL obtener el inventario publicando el evento por la API de Catalog.

#### Scenario: Flujo e2e sin siembra
- **GIVEN** el entorno de Compose levantado
- **WHEN** se ejecuta `scripts/e2e_checkout.sh`
- **THEN** el script crea y publica el evento por el Gateway, espera a que Ticketing lo proyecte y completa la compra sin invocar `scripts.seed_catalog`
