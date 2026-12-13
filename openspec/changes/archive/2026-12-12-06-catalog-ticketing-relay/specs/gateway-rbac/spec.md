## ADDED Requirements

### Requirement: Rutas de lectura de Ticketing en la tabla declarativa
La tabla de rutas del Gateway SHALL declarar `GET /events/{event_id}/availability` como pública hacia el upstream `ticketing` y `GET /orders` como exclusiva del rol `client` hacia el upstream `ticketing`, sin alterar el enrutamiento de las rutas de Catalog que comparten el prefijo `/events/{event_id}`.

#### Scenario: Disponibilidad pública hacia Ticketing
- **WHEN** un visitante anónimo invoca `GET /events/{event_id}/availability`
- **THEN** el Gateway reenvía la solicitud a `ticketing` sin exigir JWT y devuelve su respuesta

#### Scenario: Detalle del evento sigue en Catalog
- **WHEN** un visitante invoca `GET /events/{event_id}`
- **THEN** el Gateway lo reenvía a `catalog`, no a `ticketing`

#### Scenario: Listado de órdenes por rol
- **GIVEN** un usuario con rol `event_owner`
- **WHEN** invoca `GET /orders`
- **THEN** el Gateway responde 403 sin contactar a Ticketing
- **AND** con rol `client` reenvía a `ticketing` con las cabeceras de identidad reescritas
