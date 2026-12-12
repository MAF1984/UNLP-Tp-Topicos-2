# ticketing-availability Specification

## Purpose

TBD - created by archiving change 06-catalog-ticketing-relay. Update Purpose after archive.

## Requirements

### Requirement: Disponibilidad informativa por evento
El servicio Ticketing SHALL exponer `GET /events/{event_id}/availability`, sin autenticación, que responde 200 con `event_id`, `status` (`ON_SALE` o `CANCELLED`) y, por sección, `section_id`, `type`, `capacity` y `available`, calculados desde su esquema `ticketing` (sin consultar Catalog ni Redis) y evaluando `held_until` contra el reloj, de modo que un hold vencido aún no expirado por el job cuente como disponible. La respuesta es informativa: el camino de compra no la usa (ADR 004).

#### Scenario: Evento mixto con ventas y holds
- **GIVEN** un evento `ON_SALE` con una sección `NUMBERED` de 4 asientos (1 `SOLD`, 1 `HELD` vigente) y una `GENERAL` de capacidad 500 con 20 entradas retenidas
- **WHEN** un visitante anónimo invoca `GET /events/{event_id}/availability`
- **THEN** responde 200 con `status = "ON_SALE"`, la sección `NUMBERED` con `capacity = 4` y `available = 2`, y la `GENERAL` con `capacity = 500` y `available = 480`

#### Scenario: Cálculo por modalidad
- **GIVEN** una sección `NUMBERED` de 10 asientos con 3 asignaciones activas y una `GENERAL` con `zone_inventory.available = 40` y un `zone_hold` `HELD` vencido de 5 entradas
- **WHEN** se consulta la disponibilidad
- **THEN** la `NUMBERED` informa `capacity = 10` y `available = 7`, y la `GENERAL` informa `available = 45`

#### Scenario: Hold vencido cuenta como disponible
- **GIVEN** un asiento con asignación `HELD` cuyo `held_until` ya pasó y que el job de expiración todavía no procesó
- **WHEN** se consulta la disponibilidad
- **THEN** ese asiento se cuenta como disponible

#### Scenario: Evento cancelado
- **GIVEN** un evento con `event_sale` en `CANCELLED`
- **WHEN** se invoca `GET /events/{event_id}/availability`
- **THEN** responde 200 con `status = "CANCELLED"` y `available = 0` en todas sus secciones

#### Scenario: Evento desconocido
- **GIVEN** un `event_id` sin `event_sale` en Ticketing
- **WHEN** se invoca `GET /events/{event_id}/availability`
- **THEN** responde 404 con `code = "EVENT_NOT_FOUND"`

#### Scenario: Identificador inválido
- **WHEN** se invoca `GET /events/no-es-un-uuid/availability`
- **THEN** responde 422 con `code = "VALIDATION_ERROR"`

### Requirement: Detalle opcional de asientos no disponibles
Cuando la solicitud incluye `include=seats`, el servicio Ticketing SHALL agregar a cada sección `NUMBERED` el arreglo `unavailable_seat_ids` con los asientos con asignación activa (`HELD` vigente o `SOLD`); sin ese parámetro el arreglo SHALL omitirse.

#### Scenario: Mapa de asientos
- **GIVEN** una sección `NUMBERED` con 1 asiento `SOLD` y 1 `HELD` vigente
- **WHEN** se invoca `GET /events/{event_id}/availability?include=seats`
- **THEN** la sección incluye `unavailable_seat_ids` con exactamente esos 2 `seat_id`

#### Scenario: Sin el parámetro
- **WHEN** se invoca `GET /events/{event_id}/availability`
- **THEN** ninguna sección incluye `unavailable_seat_ids`
