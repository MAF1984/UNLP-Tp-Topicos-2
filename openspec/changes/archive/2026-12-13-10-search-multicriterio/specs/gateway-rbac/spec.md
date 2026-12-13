# Spec Delta

## ADDED Requirements

### Requirement: Ruta pública de búsqueda de eventos
La tabla declarativa de rutas del Gateway SHALL declarar `GET /events/search` como pública hacia el upstream `catalog`, antes de `GET /events/{event_id}`, de modo que `search` no se interprete como un identificador de evento ni se altere el enrutamiento de las demás rutas de Catalog.

#### Scenario: Búsqueda anónima hacia Catalog
- **WHEN** un visitante anónimo invoca `GET /events/search?q=jazz&page=2`
- **THEN** el Gateway reenvía la solicitud a `catalog` con su path y su query, sin exigir JWT, y devuelve su respuesta con `X-Cache`

#### Scenario: El detalle sigue en Catalog
- **WHEN** un visitante invoca `GET /events/{event_id}` con un UUID válido
- **THEN** el Gateway lo reenvía a `catalog` como antes
