# web-event-browsing Specification (Delta)

## Purpose

Define cómo la web demo muestra el catálogo público de eventos, su detalle, sus secciones y el mapa de asientos, dentro de los límites de lo que hoy expone el backend (sin ocupación en tiempo real).

## ADDED Requirements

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

### Requirement: Mapa de asientos y zonas sin ocupación
La web SHALL mostrar los asientos de cada sección `NUMBERED` agrupados por fila y ordenados por número, y las secciones `GENERAL` como zona con capacidad, sin indicar ocupación ni disponibilidad, porque el backend no expone inventario en esta etapa.

#### Scenario: Mapa de una sección numerada
- **GIVEN** una sección con las filas A y B de 5 asientos
- **WHEN** el visitante abre el detalle
- **THEN** la web muestra dos filas de 5 asientos ordenados, identificados como "A1" a "A5" y "B1" a "B5"

#### Scenario: Aviso de disponibilidad no garantizada
- **WHEN** la web muestra el mapa o las zonas
- **THEN** incluye un aviso de que la disponibilidad se confirma al retener
