# ticketing-orders-idempotency Specification

## Purpose

Define la creación de órdenes de compra en Ticketing y la semántica de idempotencia (`Idempotency-Key`) de las mutaciones, de modo que reintentos y envíos paralelos de la misma intención produzcan un único efecto.

## Requirements

### Requirement: Idempotency-Key obligatoria en POST y opcional en DELETE de holds
El sistema SHALL exigir el header `Idempotency-Key` (UUID v4) en los `POST` de Ticketing (`POST /holds` y `POST /orders`) y MUST responder 422 con el código `IDEMPOTENCY_KEY_REQUIRED` si falta o no es un UUID válido. En `DELETE /holds/{id}` el header es opcional porque la operación ya está protegida por `If-Match`; si llega, el sistema SHALL aplicarle la misma semántica de idempotencia que a los `POST`.

#### Scenario: Header ausente
- **WHEN** el cliente envía `POST /orders` sin `Idempotency-Key`
- **THEN** el sistema responde 422 con el código `IDEMPOTENCY_KEY_REQUIRED`
- **AND** no se crea ninguna orden

#### Scenario: Liberar un hold sin clave
- **GIVEN** un hold `HELD` del cliente y su versión vigente
- **WHEN** el cliente envía `DELETE /holds/{hold_id}` con `If-Match` y sin `Idempotency-Key`
- **THEN** el sistema libera el hold y responde 200 con el estado `RELEASED`

#### Scenario: Liberar un hold con clave repetida
- **GIVEN** un `DELETE /holds/{hold_id}` ya procesado con la clave K
- **WHEN** el cliente repite el `DELETE` con la misma clave K
- **THEN** el sistema responde 200 con la misma respuesta almacenada, sin volver a liberar

#### Scenario: Clave inválida en DELETE
- **WHEN** el cliente envía `DELETE /holds/{hold_id}` con un `Idempotency-Key` que no es un UUID válido
- **THEN** el sistema responde 422 con el código `IDEMPOTENCY_KEY_REQUIRED` y el hold no cambia

### Requirement: Creación de orden desde un hold
Cuando un cliente confirma la compra de un hold vigente, el sistema SHALL crear una orden en estado `PENDING_PAYMENT`, iniciar el pago y responder 202.

#### Scenario: Orden creada
- **GIVEN** un hold `HELD` vigente del cliente
- **WHEN** el cliente envía `POST /orders` con el `hold_id` y una `Idempotency-Key`
- **THEN** el sistema responde 202 con el `order_id`, el estado `PENDING_PAYMENT` y la `version`

#### Scenario: Hold inexistente o ajeno
- **WHEN** el cliente envía `POST /orders` con un `hold_id` que no existe o pertenece a otro usuario
- **THEN** el sistema responde 404 con el código `HOLD_NOT_FOUND`

#### Scenario: Hold vencido
- **GIVEN** un hold cuyo `held_until` ya pasó
- **WHEN** el cliente envía `POST /orders` con ese `hold_id`
- **THEN** el sistema responde 409 con el código `HOLD_EXPIRED`

### Requirement: Consulta de orden
El sistema SHALL devolver con 200 el estado actual de una orden al propietario que la consulta, y 404 `ORDER_NOT_FOUND` si no existe o pertenece a otro usuario.

#### Scenario: Consulta del propietario
- **GIVEN** una orden `PAID` del cliente
- **WHEN** el cliente envía `GET /orders/{order_id}`
- **THEN** el sistema responde 200 con el estado `PAID` y los tickets emitidos

### Requirement: Repetición con el mismo payload
Cuando se recibe una `Idempotency-Key` ya completada con el mismo payload, el sistema SHALL devolver el mismo código y cuerpo de la primera respuesta sin repetir ningún efecto.

#### Scenario: Reintento tras la respuesta
- **GIVEN** un `POST /orders` con clave K respondió 202 con la orden O
- **WHEN** el cliente repite la misma solicitud con clave K y el mismo payload
- **THEN** el sistema responde 202 con el mismo cuerpo que identifica a la orden O
- **AND** no se crea una segunda orden ni un segundo cobro

### Requirement: Un solo efecto bajo envíos paralelos
El sistema SHALL producir exactamente una orden y un cobro cuando la misma `Idempotency-Key` con el mismo payload llega varias veces en paralelo.

#### Scenario: Misma clave 10 veces en paralelo
- **GIVEN** un hold vigente del cliente
- **WHEN** se envían a la vez 10 solicitudes `POST /orders` con la misma clave y el mismo payload
- **THEN** existe exactamente 1 orden y 1 cobro solicitado a la pasarela
- **AND** cada solicitud recibe 202 con la orden, o 409 `IDEMPOTENCY_IN_PROGRESS` si llegó mientras la primera seguía en curso

### Requirement: Reutilización de clave con payload distinto
Cuando se recibe una `Idempotency-Key` ya usada con un payload distinto, el sistema SHALL responder 422 con el código `IDEMPOTENCY_KEY_REUSED` sin ejecutar la operación.

#### Scenario: Misma clave, otro hold
- **GIVEN** la clave K se usó para el hold H1
- **WHEN** el cliente envía `POST /orders` con la clave K y el hold H2
- **THEN** el sistema responde 422 con el código `IDEMPOTENCY_KEY_REUSED`
- **AND** no se crea ninguna orden

### Requirement: Solicitud en curso
Cuando una `Idempotency-Key` corresponde a una solicitud aún no resuelta, el sistema SHALL responder 409 con el código `IDEMPOTENCY_IN_PROGRESS` y un header `Retry-After`.

#### Scenario: Reintento mientras la primera solicitud procesa
- **GIVEN** una solicitud con clave K en proceso
- **WHEN** llega otra con la misma clave y el mismo payload
- **THEN** el sistema responde 409 con el código `IDEMPOTENCY_IN_PROGRESS`
- **AND** la respuesta incluye `Retry-After` en segundos

### Requirement: Alcance y retención de la clave
El sistema SHALL acotar la unicidad de la clave a usuario, método y ruta, y conservarla 24 horas, tras las cuales la tratará como nueva.

#### Scenario: Misma clave por otro usuario
- **GIVEN** el usuario U1 usó la clave K
- **WHEN** el usuario U2 envía una solicitud con la clave K
- **THEN** el sistema la procesa como una solicitud nueva

#### Scenario: Clave vencida
- **GIVEN** una clave K registrada hace más de 24 horas
- **WHEN** el cliente la envía de nuevo
- **THEN** el sistema la procesa como una solicitud nueva

### Requirement: Persistencia de la clave en PostgreSQL
El sistema SHALL registrar las claves de idempotencia en la base de datos de Ticketing, de modo que la garantía de un único efecto no dependa de Redis ni de ningún otro almacén auxiliar.

#### Scenario: La garantía de idempotencia no depende de Redis
- **GIVEN** una orden creada con la clave K y Ticketing sin ningún acceso a Redis
- **WHEN** el cliente repite `POST /orders` con la clave K y el mismo payload
- **THEN** el sistema responde 202 con la respuesta almacenada y no duplica la orden

### Requirement: Respuesta 503 no consume la clave
Cuando una solicitud falla con 503 `PAYMENTS_UNAVAILABLE`, el sistema SHALL dejar la `Idempotency-Key` disponible, de modo que reintentar la misma clave y payload procese la compra.

#### Scenario: Reintento con Payments recuperado
- **GIVEN** un `POST /orders` con la clave K respondió 503 `PAYMENTS_UNAVAILABLE`
- **AND** Payments se recuperó y el hold sigue vigente
- **WHEN** el cliente repite `POST /orders` con la clave K y el mismo payload
- **THEN** el sistema responde 202 con la orden en `PENDING_PAYMENT`
- **AND** existe una sola orden y un solo cobro

#### Scenario: Reintento con Payments aún caído
- **GIVEN** un `POST /orders` con la clave K respondió 503
- **WHEN** el cliente repite la solicitud con la clave K y Payments sigue caído
- **THEN** el sistema responde 503 `PAYMENTS_UNAVAILABLE` y la clave sigue disponible

### Requirement: Control de concurrencia optimista en órdenes
El sistema SHALL rechazar con 409 `STALE_VERSION` toda modificación de una orden cuya `version` no coincida con la vigente.

#### Scenario: Confirmación de pago y expiración simultáneas
- **GIVEN** una orden `PENDING_PAYMENT` en `version` 1
- **WHEN** la confirmación del pago y la expiración intentan actualizarla a la vez con `version` 1
- **THEN** una se aplica y la otra recibe 409 con el código `STALE_VERSION`

### Requirement: Transiciones válidas de orden
El sistema SHALL permitir que una orden en `PENDING_PAYMENT` pase solo a `PAID`, `FAILED`, `EXPIRED` o `FAILED_LATE_PAYMENT`, y que una orden `EXPIRED` pase solo a `PAID` o `FAILED_LATE_PAYMENT` (pago tardío). Los estados `PAID`, `FAILED` y `FAILED_LATE_PAYMENT` son finales: el sistema MUST rechazar toda transición desde ellos. `EXPIRED` no es final.

#### Scenario: Transición desde un estado final
- **GIVEN** una orden en estado `PAID`
- **WHEN** se intenta pasarla a `FAILED`
- **THEN** la operación falla y la orden sigue `PAID`

#### Scenario: Pago tardío sobre una orden vencida
- **GIVEN** una orden en estado `EXPIRED`
- **WHEN** se la pasa a `PAID` o a `FAILED_LATE_PAYMENT`
- **THEN** la transición se acepta

#### Scenario: Transición no prevista desde una orden vencida
- **GIVEN** una orden en estado `EXPIRED`
- **WHEN** se intenta pasarla a `FAILED` o a `PENDING_PAYMENT`
- **THEN** la operación falla y la orden sigue `EXPIRED`

### Requirement: Latencia de inicio de pago
El sistema SHALL responder `POST /orders` con p95 menor a 800 ms, sin contar el tiempo de la pasarela.

#### Scenario: Medición de latencia
- **WHEN** se ejecutan inicios de pago con el adaptador mock en la suite de rendimiento del change
- **THEN** el p95 es menor a 800 ms

### Requirement: Listado paginado de órdenes propias
El sistema SHALL devolver con 200 en `GET /orders` solo las órdenes del cliente autenticado, de la más reciente a la más antigua, paginadas con `page` (>= 1, por defecto 1) y `page_size` (1 a 100, por defecto 20), con filtro opcional `status` y forma `{items, total, page, page_size}`. Cada elemento SHALL incluir `order_id`, `hold_id`, `event_id`, `status`, `total_minor`, `currency`, `created_at` y `version`, sin tickets, y la respuesta SHALL llevar `Cache-Control: private, no-store`.

#### Scenario: Primera página del cliente
- **GIVEN** un cliente con 25 órdenes y otro cliente con 3
- **WHEN** el primero envía `GET /orders?page=1&page_size=20`
- **THEN** responde 200 con 20 elementos, `total = 25`, `page = 1`, `page_size = 20`, todos propios y del más reciente al más antiguo

#### Scenario: Última página parcial
- **GIVEN** un cliente con 25 órdenes
- **WHEN** envía `GET /orders?page=2&page_size=20`
- **THEN** responde 200 con 5 elementos y `total = 25`

#### Scenario: Filtro por estado
- **GIVEN** un cliente con 2 órdenes `PAID` y 1 `FAILED`
- **WHEN** envía `GET /orders?status=PAID`
- **THEN** responde 200 con 2 elementos y `total = 2`

#### Scenario: Cliente sin órdenes
- **GIVEN** un cliente sin órdenes
- **WHEN** envía `GET /orders`
- **THEN** responde 200 con `items = []` y `total = 0`

#### Scenario: Parámetros de paginación inválidos
- **WHEN** un cliente envía `GET /orders?page=0` o `GET /orders?page_size=101` o `GET /orders?status=INEXISTENTE`
- **THEN** responde 422 con `code = "VALIDATION_ERROR"`

#### Scenario: Sin credenciales o rol incorrecto
- **WHEN** se envía `GET /orders` sin identidad válida, o con un rol distinto de `client`
- **THEN** responde 401 `UNAUTHENTICATED` o 403 `FORBIDDEN` respectivamente

### Requirement: Las respuestas de órdenes no son almacenables
Ticketing SHALL responder `POST /orders` y `GET /orders/{order_id}` con `Cache-Control: private, no-store`, igual que `GET /orders`, y SHALL resolver la creación de órdenes sin leer de la caché.

#### Scenario: Cabecera al crear y consultar una orden
- **GIVEN** un cliente con un hold vigente
- **WHEN** crea la orden con `POST /orders` y la consulta con `GET /orders/{order_id}`
- **THEN** las dos respuestas incluyen `Cache-Control: private, no-store`
