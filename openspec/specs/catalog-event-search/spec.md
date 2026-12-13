# catalog-event-search Specification

## Purpose

Define la búsqueda multicriterio pública de eventos publicados en Catalog: texto libre con relevancia y tolerancia a errores de tipeo, filtros combinables por categoría, ciudad, fechas, precio, organizador y participante, orden, paginación y validación de parámetros, de acuerdo con el ADR 006.

## Requirements

### Requirement: Búsqueda pública solo de eventos publicados y vigentes
`GET /events/search` SHALL ser público y SHALL devolver únicamente eventos `PUBLISHED` con `ends_at >= now()`, con la forma `{items, total, page, page_size}`. Cada elemento SHALL incluir los campos de `GET /events` y `price_from_cents`, el precio de su sección más barata.

#### Scenario: Borradores y cancelados no aparecen
- **GIVEN** un evento `PUBLISHED` vigente, un `DRAFT`, un `CANCELLED` y un `PUBLISHED` ya finalizado, todos con "Rock" en el título
- **WHEN** un visitante anónimo envía `GET /events/search?q=rock`
- **THEN** responde HTTP 200 solo con el evento `PUBLISHED` vigente y `total = 1`

#### Scenario: Precio desde la sección más barata
- **GIVEN** un evento `PUBLISHED` con secciones de 150000 y 80000 centavos
- **WHEN** aparece en una búsqueda
- **THEN** su elemento informa `price_from_cents = 80000`

### Requirement: Búsqueda por texto con relevancia
Cuando recibe `q`, la búsqueda SHALL comparar el texto con el título, los participantes, la categoría, la sede y la descripción del evento, sin distinguir mayúsculas ni acentos y con raíces del español, y SHALL ordenar por relevancia: una coincidencia en el título SHALL rankear por encima de una en la descripción.

#### Scenario: Título sobre descripción
- **GIVEN** un evento con "Jazz" en el título y otro con "jazz" solo en la descripción
- **WHEN** se busca `q=jazz`
- **THEN** ambos aparecen y el del título precede al de la descripción

#### Scenario: Acentos y plurales
- **GIVEN** un evento titulado "Festival de Música"
- **WHEN** se busca `q=musica` y luego `q=festivales`
- **THEN** ambas búsquedas devuelven ese evento

#### Scenario: Participante
- **GIVEN** un evento con el participante "Los Rockeros"
- **WHEN** se busca `q=rockeros`
- **THEN** el evento aparece en los resultados

### Requirement: Tolerancia a errores de tipeo
La búsqueda SHALL encontrar eventos cuyo título difiera del texto buscado por pocos caracteres, usando similitud de trigramas, y SHALL ordenar los resultados aproximados después de las coincidencias exactas.

#### Scenario: Una letra de menos
- **GIVEN** un evento titulado "Festival de Jazz"
- **WHEN** se busca `q=Festival de Jaz`
- **THEN** el evento aparece en los resultados

#### Scenario: Texto sin relación
- **GIVEN** eventos de música y teatro
- **WHEN** se busca `q=xqzvkw`
- **THEN** responde HTTP 200 con `items = []` y `total = 0`

### Requirement: Filtros combinables
La búsqueda SHALL aceptar `category`, `city`, `from`, `to`, `min_price_cents`, `max_price_cents`, `organizer` y `participant`, SHALL combinarlos con `AND` entre sí y con `q`, y SHALL comparar categoría y ciudad sin distinguir mayúsculas. `from` y `to` SHALL acotar `starts_at` de forma inclusiva. Un evento cumple el rango de precios si al menos una de sus secciones lo cumple.

#### Scenario: Categoría y ciudad
- **GIVEN** eventos de `MUSIC` en La Plata, de `MUSIC` en Rosario y de `THEATER` en La Plata
- **WHEN** se envía `GET /events/search?category=music&city=la plata`
- **THEN** devuelve solo el evento de `MUSIC` en La Plata

#### Scenario: Rango de fechas
- **GIVEN** eventos que empiezan el 2027-03-10, 2027-03-20 y 2027-04-05
- **WHEN** se envía `GET /events/search?from=2027-03-15T00:00:00Z&to=2027-03-31T23:59:59Z`
- **THEN** devuelve solo el evento del 2027-03-20

#### Scenario: Rango de precios
- **GIVEN** un evento con secciones de 50000 y 200000 centavos y otro con una sola sección de 300000
- **WHEN** se envía `GET /events/search?min_price_cents=40000&max_price_cents=100000`
- **THEN** devuelve solo el primer evento

#### Scenario: Organizador y participante
- **GIVEN** eventos de dos organizadores y un participante "Banda Uno" en uno de ellos
- **WHEN** se filtra por `organizer` y luego por `participant=banda uno`
- **THEN** cada filtro devuelve exactamente los eventos que le corresponden

#### Scenario: Texto y filtros juntos
- **GIVEN** dos eventos con "festival" en el título, uno en La Plata y otro en Rosario
- **WHEN** se envía `GET /events/search?q=festival&city=Rosario`
- **THEN** devuelve solo el de Rosario

### Requirement: Orden y paginación
La búsqueda SHALL aceptar `sort = relevance` o `sort = date`. Con `q`, el orden por defecto SHALL ser `relevance` (puntaje descendente y desempate por `starts_at` e `id`); sin `q`, o con `sort=date`, SHALL ordenar por `starts_at` ascendente e `id`. La paginación SHALL usar `page` (>= 1, por defecto 1) y `page_size` (1 a 100, por defecto 20) y `total` SHALL contar todos los resultados.

#### Scenario: Orden por fecha con texto
- **GIVEN** tres eventos que contienen "show" y empiezan en fechas distintas
- **WHEN** se envía `GET /events/search?q=show&sort=date`
- **THEN** los resultados vienen por `starts_at` ascendente

#### Scenario: Página parcial
- **GIVEN** 25 eventos que cumplen la búsqueda
- **WHEN** se envía `GET /events/search?page=2&page_size=20`
- **THEN** responde con 5 elementos y `total = 25`

### Requirement: Validación de parámetros
La búsqueda SHALL responder HTTP 422 con `error.code = "VALIDATION_ERROR"` si `q` supera los 100 caracteres, si `from` es posterior a `to`, si `min_price_cents` supera a `max_price_cents` o es negativo, si `page` o `page_size` están fuera de rango, si `sort` no es `relevance` ni `date`, o si `organizer` no es un UUID.

#### Scenario: Rango de fechas invertido
- **WHEN** se envía `GET /events/search?from=2027-05-01T00:00:00Z&to=2027-04-01T00:00:00Z`
- **THEN** responde HTTP 422 con `error.code = "VALIDATION_ERROR"`

#### Scenario: Parámetros fuera de rango
- **WHEN** se envía `GET /events/search?page=0` o `page_size=101` o `sort=precio` o `organizer=no-es-un-uuid`
- **THEN** cada solicitud responde HTTP 422 con `error.code = "VALIDATION_ERROR"`

### Requirement: El índice refleja el estado del evento al instante
El índice de texto SHALL actualizarse en la misma transacción que el alta o la edición del evento, de modo que sin caché un evento recién publicado SHALL aparecer, y uno cancelado o editado SHALL reflejar su estado, en la búsqueda siguiente.

#### Scenario: Evento editado
- **GIVEN** un evento `PUBLISHED` titulado "Rock Fest"
- **WHEN** su owner cambia el título a "Jazz Fest" y alguien busca `q=jazz` y luego `q=rock`
- **THEN** la primera búsqueda lo encuentra y la segunda ya no

#### Scenario: Evento cancelado
- **GIVEN** un evento `PUBLISHED` que aparece en una búsqueda
- **WHEN** su owner lo cancela
- **THEN** la búsqueda siguiente ya no lo incluye

### Requirement: Latencia de la búsqueda
La búsqueda SHALL responder con p95 menor a 500 ms (ADR 012) sobre un catálogo de al menos 2.000 eventos publicados.

#### Scenario: Catálogo grande
- **GIVEN** 2.000 eventos publicados
- **WHEN** se ejecutan 200 búsquedas de texto con filtros combinados
- **THEN** el p95 de las respuestas es menor a 500 ms
