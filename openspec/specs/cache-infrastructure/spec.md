# cache-infrastructure Specification

## Purpose

Define la instancia de caché dedicada y las reglas comunes de las lecturas cacheadas: degradación a PostgreSQL sin errores 5xx, protección contra cache stampede, TTL con jitter y observabilidad (cabecera `X-Cache` y métricas), de acuerdo con el ADR 004.

## Requirements

### Requirement: Instancia de caché dedicada y no autoritativa
El entorno SHALL proveer una instancia Redis de caché distinta de la usada para sesiones y estado, con memoria acotada, política de evicción `allkeys-lru` y sin persistencia. Ningún dato cacheado SHALL ser fuente de verdad. Con `CACHE_ENABLED` distinto de `true`, los servicios SHALL leer de PostgreSQL sin abrir conexión con la caché.

#### Scenario: Instancia de caché separada
- **GIVEN** el entorno levantado con Docker Compose
- **WHEN** se consulta la configuración del servicio `redis-cache`
- **THEN** su `maxmemory-policy` es `allkeys-lru`, tiene `maxmemory` definido, no persiste datos y es una instancia distinta de `redis`

#### Scenario: Caché desactivada
- **GIVEN** `CACHE_ENABLED=false` en Catalog y en Ticketing
- **WHEN** se piden el detalle de un evento y su disponibilidad
- **THEN** ambas respuestas salen de PostgreSQL, no se abre conexión con `redis-cache` y la cabecera `X-Cache` vale `BYPASS`

### Requirement: Degradación sin errores 5xx ante una caché caída
Si la caché no responde dentro de su plazo, el servicio SHALL tratar la lectura como un fallo de caché y responder desde PostgreSQL con el mismo contenido, sin HTTP 5xx. Tras fallos consecutivos SHALL abrir un circuit breaker que omite la caché durante una ventana, y mientras tanto SHALL limitar la concurrencia de las lecturas directas a la base.

#### Scenario: Redis detenido
- **GIVEN** `redis-cache` detenido y Catalog en ejecución
- **WHEN** un visitante pide `GET /events/{event_id}` de un evento `PUBLISHED`
- **THEN** Catalog responde HTTP 200 con el detalle leído de PostgreSQL y `X-Cache: BYPASS`

#### Scenario: Circuito abierto
- **GIVEN** cinco fallos consecutivos de la caché
- **WHEN** llegan nuevas lecturas durante la ventana del breaker
- **THEN** el servicio no intenta contactar a la caché, responde desde PostgreSQL y el número de lecturas directas simultáneas no supera el límite configurado

#### Scenario: Recuperación de la caché
- **GIVEN** el breaker abierto y `redis-cache` nuevamente disponible
- **WHEN** vence la ventana y llega una lectura
- **THEN** el servicio prueba la caché, cierra el breaker si responde y las lecturas siguientes vuelven a registrar `HIT` o `MISS`

### Requirement: Protección contra cache stampede
Ante varias lecturas simultáneas de una clave ausente o vencida, cada instancia SHALL ejecutar una sola carga contra PostgreSQL y compartir su resultado. Mientras una entrada esté vencida pero dentro de su ventana de gracia, el servicio SHALL responder con el valor anterior (`STALE`) y renovarlo en segundo plano.

#### Scenario: Mil lecturas simultáneas de una clave vencida
- **GIVEN** una clave de detalle vencida y sin valor anterior
- **WHEN** llegan 1.000 solicitudes simultáneas a la misma instancia
- **THEN** se ejecuta una sola consulta a PostgreSQL y las 1.000 respuestas son idénticas

#### Scenario: Entrada vencida dentro de la ventana de gracia
- **GIVEN** una entrada vencida cuyo valor anterior sigue dentro de la ventana de gracia
- **WHEN** llega una lectura
- **THEN** responde de inmediato con el valor anterior y `X-Cache: STALE`, y la renovación ocurre en segundo plano una sola vez

### Requirement: TTL con jitter
Cada entrada SHALL guardarse con un TTL base de su tipo desplazado por un jitter aleatorio de hasta ±15 %, para evitar vencimientos simultáneos.

#### Scenario: TTL dentro del rango
- **GIVEN** un TTL base de 60 s para el detalle de evento
- **WHEN** se guardan 100 entradas de detalle
- **THEN** el TTL de cada una está entre 51 s y 69 s

### Requirement: Observabilidad de la caché
Cada respuesta cacheable SHALL incluir la cabecera `X-Cache` con `HIT`, `MISS`, `STALE` o `BYPASS`, y cada servicio SHALL exponer métricas Prometheus de lecturas por resultado, invalidaciones por tipo de evento y estado del breaker.

#### Scenario: Acierto y fallo
- **GIVEN** un detalle de evento `PUBLISHED` que no está en caché
- **WHEN** se lo pide dos veces seguidas
- **THEN** la primera respuesta lleva `X-Cache: MISS` y la segunda `X-Cache: HIT`

#### Scenario: Métricas expuestas
- **WHEN** se consulta `GET /metrics` de Catalog tras esas dos lecturas
- **THEN** el contador de lecturas de caché registra al menos un `miss` y un `hit` para el detalle de evento
