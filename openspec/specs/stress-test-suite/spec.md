# stress-test-suite Specification

## Purpose

Define la suite de pruebas de carga que valida los requisitos no funcionales del ADR 012 contra el stack real por el Gateway: sus escenarios, su escala parametrizable y los umbrales que deciden si la corrida pasa o falla.

## Requirements

### Requirement: Ejecución reproducible con resultado pasa o falla
Cuando se ejecute el comando de la suite, la suite SHALL correr los escenarios pedidos contra el stack de Compose por el Gateway y terminar con código de salida 0 solo si todos los umbrales se cumplen y las comprobaciones de integridad pasan. Si algún umbral falla, la suite SHALL terminar con código distinto de 0 y nombrar cada umbral incumplido con su valor medido y su límite.

#### Scenario: Todos los umbrales se cumplen
- **GIVEN** el stack levantado y sano
- **WHEN** se ejecuta la suite a escala reducida
- **THEN** imprime un resumen con cada umbral en estado "pasa" y termina con código 0

#### Scenario: Un umbral se incumple
- **GIVEN** un umbral de p95 más estricto que la latencia real
- **WHEN** se ejecuta el escenario que lo usa
- **THEN** el resumen marca ese umbral como "falla" con el valor medido y su límite, y la suite termina con código distinto de 0

#### Scenario: El stack normal no se altera
- **WHEN** se ejecuta `docker compose up -d` sin pedir el perfil de la prueba
- **THEN** no se inicia ningún contenedor de la suite

### Requirement: Escala y duración parametrizables
La suite SHALL aceptar la cantidad de usuarios virtuales y la duración de cada escenario como parámetros, con un valor por defecto reducido para una corrida rápida y un valor completo opcional (10.000 usuarios virtuales en la apertura y 30 minutos en la resistencia) que SHALL pedirse de forma explícita, y SHALL informar en su resumen la escala realmente ejecutada.

#### Scenario: Corrida reducida por defecto
- **WHEN** se ejecuta la suite sin parámetros
- **THEN** usa la escala reducida y el resumen indica cuántos usuarios y cuánto tiempo se ejecutaron

#### Scenario: Escala completa pedida
- **WHEN** se ejecuta la suite pidiendo de forma explícita la escala completa
- **THEN** la apertura usa 10.000 usuarios virtuales y la resistencia dura 30 minutos

### Requirement: Apertura masiva con sala de espera
En el escenario de apertura, los usuarios virtuales SHALL entrar a la vez a la cola de un evento con `requires_queue = true` y comprar tras ser admitidos, mientras otro evento sin cola recibe compras. La suite SHALL verificar que una compra sin token recibe 403 `ADMISSION_REQUIRED`, que las admisiones respetan el orden de llegada, la tasa N y el tope K, que el p95 de `POST /holds` del evento sin cola es menor a 400 ms (p99 menor a 1 s) y que los 5xx son menos del 1 % de las solicitudes.

#### Scenario: Compra sin token de admisión
- **GIVEN** un evento con cola y un usuario que no pasó por ella
- **WHEN** invoca `POST /holds`
- **THEN** responde HTTP 403 con `error.code = "ADMISSION_REQUIRED"`

#### Scenario: Orden y tope de la admisión
- **GIVEN** N usuarios entrando a la cola en un orden conocido
- **WHEN** la sala de espera los admite
- **THEN** se admiten en el mismo orden, sin superar N admisiones por segundo ni K compradores activos

#### Scenario: Latencia del evento sin cola durante la apertura
- **WHEN** corre la apertura completa
- **THEN** el p95 de `POST /holds` del evento sin cola es menor a 400 ms y los 5xx son menos del 1 %

### Requirement: Contención sobre un mismo asiento y una misma zona
En el escenario de contención, muchos clientes SHALL competir a la vez por el mismo asiento numerado y por la misma zona general. Exactamente un cliente SHALL recibir HTTP 201 por el asiento y los demás HTTP 409 `SEAT_UNAVAILABLE`; en la zona, la suma de lugares concedidos SHALL ser menor o igual a su capacidad y el resto SHALL recibir HTTP 409 `ZONE_SOLD_OUT`.

#### Scenario: Cien clientes por un asiento
- **GIVEN** 100 clientes con la misma solicitud de hold sobre un asiento libre
- **WHEN** la envían a la vez
- **THEN** uno recibe HTTP 201 y los otros 99 reciben HTTP 409 `SEAT_UNAVAILABLE`

#### Scenario: Zona con capacidad limitada
- **GIVEN** una zona general con capacidad 50 y 200 clientes que piden 1 lugar cada uno
- **WHEN** compiten a la vez
- **THEN** 50 reciben HTTP 201 y 150 reciben HTTP 409 `ZONE_SOLD_OUT`

### Requirement: Lectura intensiva del catálogo con y sin caché
En el escenario de lectura, la suite SHALL leer el detalle de eventos y la búsqueda con carga sostenida, primero con la caché caliente y después con la caché detenida. Con la caché caliente, el p95 del detalle de evento SHALL ser menor a 200 ms con un hit ratio de al menos 90 % y el p95 de la búsqueda menor a 500 ms; sin caché, SHALL responder HTTP 200 con `X-Cache: BYPASS`, sin 5xx.

#### Scenario: Caché caliente
- **GIVEN** la caché de detalle precalentada
- **WHEN** se ejecuta la lectura intensiva del detalle de un evento
- **THEN** el p95 es menor a 200 ms y el hit ratio de `cache_requests_total` es de al menos 90 %

#### Scenario: Búsqueda bajo carga
- **WHEN** se ejecutan búsquedas de texto con filtros combinados sobre un catálogo de al menos 2.000 eventos
- **THEN** el p95 de `GET /events/search` es menor a 500 ms

#### Scenario: Caché detenida
- **GIVEN** `redis-cache` detenido durante la lectura
- **WHEN** continúan las solicitudes de lectura
- **THEN** responden HTTP 200 con `X-Cache: BYPASS` y no hay respuestas 5xx

### Requirement: Caos durante la carga
En el escenario de caos, la suite SHALL detener Redis, Payments y RabbitMQ, de a uno, mientras mantiene la carga de compra, y volver a levantarlos. Sin Payments, el inicio de un pago SHALL responder HTTP 503 `PAYMENTS_UNAVAILABLE` con `Retry-After` y sin consumir la `Idempotency-Key`; sin RabbitMQ, las compras SHALL seguir respondiendo con normalidad y los eventos SHALL quedar en el outbox; tras recuperarse cada servicio, el sistema SHALL volver a operar sin intervención.

#### Scenario: Payments detenido
- **GIVEN** carga de compras en curso y Payments detenido
- **WHEN** un cliente inicia un pago
- **THEN** responde HTTP 503 `PAYMENTS_UNAVAILABLE` con `Retry-After`

#### Scenario: RabbitMQ detenido
- **GIVEN** carga de compras en curso y RabbitMQ detenido
- **WHEN** los clientes crean holds y órdenes
- **THEN** las solicitudes responden con normalidad y las filas del outbox quedan pendientes

#### Scenario: Recuperación
- **GIVEN** un servicio detenido durante la carga
- **WHEN** se lo vuelve a levantar
- **THEN** las solicitudes vuelven a responder con normalidad sin reiniciar el resto del stack

### Requirement: Resistencia sostenida
En el escenario de resistencia, la suite SHALL mantener la carga de compra durante la duración pedida (30 minutos en la escala completa) y SHALL evaluar los umbrales de latencia y de errores sobre toda la corrida y los 5xx sobre cada ventana de 5 minutos, sin que ninguna supere el 1 %.

#### Scenario: Corrida de 30 minutos
- **WHEN** corre la resistencia completa
- **THEN** el resumen informa el p95 de `POST /holds` de toda la corrida y los 5xx de cada ventana de 5 minutos, y todos cumplen sus umbrales

#### Scenario: Una ventana supera el límite de errores
- **GIVEN** una ventana de 5 minutos con más del 1 % de respuestas 5xx
- **WHEN** termina la corrida
- **THEN** el resumen marca esa ventana como "falla" y la suite termina con código distinto de 0
