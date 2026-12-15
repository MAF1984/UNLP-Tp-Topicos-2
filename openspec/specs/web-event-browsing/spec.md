# web-event-browsing Specification

## Purpose

Define cómo la web demo muestra el catálogo público de eventos, su detalle, sus secciones y el mapa de asientos, dentro de los límites de lo que hoy expone el backend (sin ocupación en tiempo real).

## Requirements

### Requirement: Listado público paginado con filtros
La web SHALL mostrar el listado de eventos publicados con `GET /events`, con paginación y filtros por categoría y ciudad, accesible sin sesión.

#### Scenario: Listado con eventos
- **GIVEN** 25 eventos publicados y `page_size` 20
- **WHEN** un visitante abre el listado
- **THEN** la web muestra 20 eventos con título, fecha, ciudad y categoría, y un enlace a la página siguiente

#### Scenario: Filtro por ciudad
- **WHEN** el visitante filtra por ciudad
- **THEN** la web llama a `GET /events` con el parámetro `city` y muestra solo los eventos devueltos

#### Scenario: Sin resultados
- **GIVEN** un filtro que no coincide con ningún evento
- **WHEN** el Gateway devuelve `items` vacío
- **THEN** la web muestra un mensaje de que no hay eventos

### Requirement: Detalle del evento con sus secciones
La web SHALL mostrar el detalle de un evento (descripción, sede, participantes, fechas en UTC) y sus secciones con nombre, tipo, precio y moneda, tomando los importes de `price_cents` y formateándolos en unidades de moneda.

#### Scenario: Evento mixto
- **GIVEN** un evento publicado con una sección `NUMBERED` de `price_cents` 1500000 y una `GENERAL` de `price_cents` 500000, ambas en `ARS`
- **WHEN** el visitante abre el detalle
- **THEN** la web muestra ambas secciones con los precios 15.000,00 y 5.000,00 en ARS

#### Scenario: Evento inexistente o no visible
- **WHEN** el Gateway responde 404 al pedir el detalle
- **THEN** la web muestra una página de evento no encontrado con el `request_id`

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

### Requirement: Opciones de filtro a partir de todos los eventos publicados
Los desplegables de ciudad y categoría de la Home SHALL incluir los valores de todos los eventos publicados, con independencia de la página y de los filtros aplicados.

#### Scenario: Ciudad que solo aparece en la segunda página
- **GIVEN** más de 20 eventos publicados y `Salta` presente solo a partir de la segunda página
- **WHEN** un visitante abre `/`
- **THEN** la web responde 200 y el desplegable de ciudad incluye `Salta`

#### Scenario: Filtro aplicado
- **WHEN** el visitante filtra por una ciudad
- **THEN** los desplegables siguen ofreciendo las demás ciudades y categorías publicadas

#### Scenario: Catálogo no disponible para las opciones
- **WHEN** falla la consulta con la que se arman las opciones
- **THEN** la Home responde 200 con las opciones por defecto y las de los eventos mostrados
