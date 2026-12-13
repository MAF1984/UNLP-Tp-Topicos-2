# catalog-search-cache Specification

## Purpose

Define cómo se cachean los resultados de la búsqueda de eventos con la infraestructura de caché de Catalog: TTL, clave con versión de namespace, invalidación por los eventos de Catalog y degradación sin errores 5xx, de acuerdo con los ADR 004 y 006.

## Requirements

### Requirement: Resultados de búsqueda desde la caché
`GET /events/search` SHALL servir desde la caché cada combinación de parámetros normalizados con TTL base de 30 s y SHALL informar el resultado en `X-Cache`. Los parámetros equivalentes (texto con distinto uso de mayúsculas o espacios repetidos) SHALL compartir la misma entrada.

#### Scenario: Misma búsqueda dos veces
- **GIVEN** una búsqueda `q=festival&city=La Plata` sin entrada en caché
- **WHEN** se envía dos veces
- **THEN** la primera respuesta lleva `X-Cache: MISS`, la segunda `X-Cache: HIT` y ambas tienen el mismo cuerpo

#### Scenario: Texto equivalente
- **GIVEN** la búsqueda `q=Festival  Jazz` ya cacheada
- **WHEN** se envía `q=festival jazz`
- **THEN** la respuesta lleva `X-Cache: HIT`

#### Scenario: Parámetros distintos, entradas distintas
- **GIVEN** la búsqueda `q=festival&page=1` cacheada
- **WHEN** se envía `q=festival&page=2` y luego `q=teatro&page=1`
- **THEN** ambas respuestas son `MISS`

### Requirement: Invalidación con los eventos de Catalog
Las búsquedas cacheadas SHALL compartir la versión de namespace de los listados públicos: al procesarse `catalog.event.published.v1`, `catalog.event.updated.v1` o `catalog.event.cancelled.v1`, todas las búsquedas cacheadas SHALL quedar obsoletas, y `catalog.section.capacity_changed.v1` SHALL no invalidarlas.

#### Scenario: Evento publicado
- **GIVEN** una búsqueda cacheada que no incluye un evento recién publicado
- **WHEN** se procesa su `catalog.event.published.v1`
- **THEN** la búsqueda siguiente es `MISS` e incluye el evento, en menos de 5 s desde la publicación

#### Scenario: Evento cancelado
- **GIVEN** una búsqueda cacheada que incluye un evento
- **WHEN** se procesa su `catalog.event.cancelled.v1`
- **THEN** la búsqueda siguiente es `MISS` y ya no lo incluye, en menos de 5 s desde la cancelación

#### Scenario: Cambio de capacidad
- **GIVEN** una búsqueda cacheada
- **WHEN** se procesa un `catalog.section.capacity_changed.v1`
- **THEN** la búsqueda siguiente sigue siendo `HIT`

### Requirement: Lo que no se cachea y degradación
La búsqueda SHALL NOT guardar en la caché las respuestas de error. Si la caché no está disponible o está desactivada, SHALL responder desde PostgreSQL con HTTP 200, el mismo contenido y `X-Cache: BYPASS`.

#### Scenario: Parámetros inválidos
- **WHEN** se envía dos veces `GET /events/search?page=0`
- **THEN** ambas respuestas son HTTP 422 y ninguna queda en la caché

#### Scenario: Redis detenido
- **GIVEN** `redis-cache` detenido
- **WHEN** se envía `GET /events/search?q=festival`
- **THEN** responde HTTP 200 con los resultados de PostgreSQL y `X-Cache: BYPASS`
