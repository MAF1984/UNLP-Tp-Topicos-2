# catalog-read-cache Specification

## Purpose

Define qué lecturas públicas de Catalog se sirven desde la caché distribuida (detalle de evento publicado, listados públicos y grilla de asientos), con qué TTL y clave, y cuáles nunca pasan por la caché compartida por depender de la identidad o del estado del evento.

## Requirements

### Requirement: Detalle de evento publicado desde caché
`GET /events/{event_id}` SHALL servir desde la caché el detalle de un evento `PUBLISHED`, con TTL base de 60 s, y SHALL devolver el mismo contenido a cualquier solicitante porque el detalle de un evento publicado no depende de quién pregunta.

#### Scenario: Segundo pedido del mismo detalle
- **GIVEN** un evento `PUBLISHED` que todavía no está en caché
- **WHEN** un visitante anónimo y luego un cliente autenticado piden `GET /events/{event_id}`
- **THEN** ambos reciben HTTP 200 con el mismo cuerpo, el primero con `X-Cache: MISS` y el segundo con `X-Cache: HIT`

### Requirement: Grilla de asientos de una sección publicada desde caché
`GET /events/{event_id}/sections/{section_id}/seats` SHALL servir desde la caché la grilla de una sección de un evento `PUBLISHED`, con TTL base de 10 min, porque el layout numerado es inmutable una vez publicado. Cada sección SHALL tener su propia entrada y la respuesta SHALL ser la misma para cualquier solicitante.

#### Scenario: Misma grilla pedida dos veces
- **GIVEN** una sección `NUMBERED` de 5.000 asientos de un evento `PUBLISHED`, sin entrada en caché
- **WHEN** un visitante anónimo pide dos veces `GET /events/{event_id}/sections/{section_id}/seats`
- **THEN** ambas respuestas son HTTP 200 con los mismos 5.000 asientos, la primera con `X-Cache: MISS` y la segunda con `X-Cache: HIT`

#### Scenario: Secciones distintas, entradas distintas
- **GIVEN** la grilla de una sección ya en caché
- **WHEN** se pide la grilla de otra sección del mismo evento
- **THEN** la respuesta es `MISS` y la primera sección sigue siendo `HIT`

#### Scenario: Grilla de un borrador
- **GIVEN** un evento en `DRAFT` con una sección `NUMBERED`
- **WHEN** su owner pide la grilla dos veces
- **THEN** ambas respuestas son HTTP 200 con `X-Cache: BYPASS`

### Requirement: Lecturas dependientes de identidad o estado no se cachean
Catalog SHALL NOT guardar en la caché compartida el detalle ni las grillas de asientos de eventos que no estén `PUBLISHED`, las respuestas de `GET /events/mine`, las respuestas de error ni cualquier respuesta que dependa del actor autenticado.

#### Scenario: Borrador visto por su owner
- **GIVEN** un evento en `DRAFT` de `owner-1`
- **WHEN** `owner-1` pide `GET /events/{event_id}` dos veces
- **THEN** ambas respuestas son HTTP 200 con `X-Cache: BYPASS` y un visitante anónimo recibe HTTP 404 con `error.code = "EVENT_NOT_FOUND"`

#### Scenario: Evento inexistente
- **WHEN** un visitante pide dos veces `GET /events/{event_id}` de un identificador sin evento
- **THEN** ambas respuestas son HTTP 404 y ninguna queda guardada en la caché

### Requirement: Listados públicos con versión de namespace
`GET /events` SHALL servir desde la caché cada combinación de filtros y paginación con TTL base de 30 s, usando una clave que incluya la versión vigente del namespace de listados, de modo que subir esa versión deje obsoletas todas las páginas a la vez.

#### Scenario: Filtros distintos, entradas distintas
- **GIVEN** un listado pedido con `category=MUSIC&page=1`
- **WHEN** se pide después `category=THEATER&page=1`
- **THEN** la segunda respuesta es `MISS` con su propio contenido y una nueva consulta de la primera sigue siendo `HIT`

#### Scenario: Nueva versión del namespace
- **GIVEN** un listado en caché y la versión del namespace incrementada
- **WHEN** se repite el mismo pedido
- **THEN** la respuesta es `MISS` y se arma con los datos actuales de PostgreSQL

### Requirement: Una lectura anterior a la invalidación no deja datos viejos
Si una invalidación ocurre mientras una lectura está consultando PostgreSQL, el servicio SHALL descartar el resultado de esa lectura para la caché, de modo que no reponga un valor anterior al cambio. La respuesta a quien lo pidió SHALL entregarse igual.

#### Scenario: Invalidación durante la carga
- **GIVEN** una lectura de un detalle ausente de la caché que ya consultó PostgreSQL
- **WHEN** se invalida ese evento antes de que la lectura guarde su resultado
- **THEN** la lectura responde HTTP 200 y no escribe en la caché; la lectura siguiente es `MISS` con los datos nuevos

### Requirement: Evento cancelado deja de verse públicamente
Una vez invalidadas las entradas de un evento cancelado, `GET /events/{event_id}` y las grillas de sus secciones SHALL responder HTTP 404 a visitantes anónimos y el evento SHALL dejar de aparecer en los listados públicos.

#### Scenario: Cancelación de un evento con detalle en caché
- **GIVEN** un evento `PUBLISHED` con su detalle, la grilla de una sección y un listado en caché
- **WHEN** el owner lo cancela y se procesa `catalog.event.cancelled.v1`
- **THEN** el visitante anónimo recibe HTTP 404 en el detalle y en la grilla, y el listado ya no incluye el evento, en menos de 5 s desde la cancelación
