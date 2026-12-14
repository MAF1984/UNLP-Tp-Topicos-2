# Spec Delta

## ADDED Requirements

### Requirement: Búsqueda multicriterio de eventos (FTS)
La Home `/` SHALL ofrecer búsqueda por texto libre (`search_q`) y filtros combinables (`category`, `city`, rango de fechas `from`/`to`, orden `sort`) conectados a `GET /events/search` cuando se ingresen criterios de búsqueda avanzada, manteniendo el bloque independiente de recomendaciones semánticas RAG (`?q=`) y degradando a mensajes claros cuando no haya coincidencias.

#### Scenario: Búsqueda por texto libre y orden con GET /events/search
- **WHEN** un visitante busca eventos ingresando texto en el buscador del catálogo (`search_q=jazz`) o fechas/orden (`sort=date`)
- **THEN** la web consulta `GET /events/search` con los parámetros ingresados y muestra los resultados paginados con sus filtros preservados

#### Scenario: Búsqueda multicriterio sin resultados
- **GIVEN** una combinación de texto y ciudad sin coincidencias
- **WHEN** `GET /events/search` devuelve `items` vacío
- **THEN** la web muestra un aviso claro de que no se encontraron eventos y permite limpiar los filtros

### Requirement: Disponibilidad real en el mapa de asientos y zonas
En el detalle de un evento publicado, la web SHALL consultar `GET /events/{id}/availability?include=seats` para mostrar el mapa numerado (por fila y número) con los asientos de `unavailable_seat_ids` deshabilitados y el cupo disponible real (`available / capacity`) en zonas generales. Ante error o 404 SHALL degradar silenciosamente al layout del catálogo con el aviso de confirmación al retener.

#### Scenario: Mapa de una sección numerada con asientos ocupados
- **GIVEN** un evento con sección numerada de filas A y B (5 asientos cada una) donde `A2` figura en `unavailable_seat_ids`
- **WHEN** el visitante o cliente abre el detalle del evento
- **THEN** la web muestra las filas A y B ordenadas ("A1" a "A5", "B1" a "B5") con `A2` marcado como ocupado y deshabilitado para selección

#### Scenario: Zona general con cupo disponible real
- **GIVEN** una sección `GENERAL` con capacidad 100 y `available = 18` en `GET /events/{id}/availability`
- **WHEN** se abre el detalle del evento
- **THEN** la web muestra el cupo disponible real (`18 / 100`) y limita el selector de cantidad al mínimo entre `max_per_order` y `available`

#### Scenario: Degradación silenciosa si disponibilidad no responde
- **GIVEN** que `GET /events/{id}/availability?include=seats` responde 404 o 503
- **WHEN** un visitante abre el detalle del evento
- **THEN** la web responde HTTP 200 mostrando el mapa y las zonas del catálogo con el aviso de que la disponibilidad se confirma al retener

### Requirement: Diseño visual responsivo ByteTicket Web v2
La web SHALL servirse con una hoja de estilos propia (`/static/styles.css`) de estética moderna oscura y alto contraste (inspirada en `ticketya.app`), presentando barra superior fija según rol, *hero* de búsqueda en la Home, grilla responsiva de *cards* de eventos con badges (categoría, ciudad, fecha y badge "Sala de espera" cuando `requires_queue` es verdadero) y mapa visual con escenario y leyenda de estados.

#### Scenario: Home muestra hoja de estilos propia y cards con badges
- **GIVEN** al menos un evento publicado con `requires_queue = true`
- **WHEN** un visitante abre la Home `/`
- **THEN** la página referencia `/static/styles.css`, presenta la grilla de *cards* con categoría, ciudad y badge "Sala de espera"

## REMOVED Requirements

### Requirement: Mapa de asientos y zonas sin ocupación
**Reason**: Ticketing ya expone `GET /events/{id}/availability?include=seats` desde `06-catalog-ticketing-relay`, por lo que el mapa deja de mostrarse sin ocupación.
**Migration**: Reemplazado por `Disponibilidad real en el mapa de asientos y zonas`, que conserva el agrupamiento por filas y el aviso de confirmación al retener (con degradación silenciosa cuando el endpoint no está disponible).
