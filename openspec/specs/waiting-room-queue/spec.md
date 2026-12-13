# waiting-room-queue Specification

## Purpose

Define la cola virtual FIFO por evento del servicio Waiting Room: entrada, posición, salida, *heartbeat*, equidad, límite de consultas y degradación *fail closed*, de acuerdo con el ADR 003.

## Requirements

### Requirement: Entrar en la cola de un evento con cola
`POST /waiting-room/events/{event_id}/join` SHALL ubicar al cliente autenticado al final de la cola del evento y responder HTTP 200 con `status = "WAITING"`, `position` (1 es el próximo), `ahead` y `poll_after_ms`. Solo SHALL aceptarlo para eventos `PUBLISHED` con `requires_queue = true`; en otro caso SHALL responder 409 `QUEUE_NOT_REQUIRED`, o 404 `EVENT_NOT_FOUND` si el evento no existe o está cancelado.

#### Scenario: Primer ingreso
- **GIVEN** un evento publicado con `requires_queue = true` y una cola con 2 personas
- **WHEN** un cliente autenticado invoca `POST /waiting-room/events/{event_id}/join`
- **THEN** responde HTTP 200 con `status = "WAITING"`, `position = 3` y `ahead = 2`

#### Scenario: Evento sin cola
- **GIVEN** un evento publicado con `requires_queue = false`
- **WHEN** un cliente invoca el `join`
- **THEN** responde HTTP 409 con `error.code = "QUEUE_NOT_REQUIRED"` y no se crea ninguna cola

#### Scenario: Evento inexistente o cancelado
- **WHEN** un cliente invoca el `join` de un evento desconocido o cancelado
- **THEN** responde HTTP 404 con `error.code = "EVENT_NOT_FOUND"`

#### Scenario: Sin credenciales o con otro rol
- **WHEN** se invoca el `join` sin JWT, o con un JWT de rol distinto de `client`
- **THEN** responde HTTP 401 `UNAUTHENTICATED` o HTTP 403 `FORBIDDEN_ROLE`, respectivamente

### Requirement: Orden FIFO y una sola posición por usuario
La cola SHALL atender a las personas en el orden en que entraron y SHALL mantener una sola posición por usuario y evento: un nuevo `join` de quien ya está en la cola SHALL devolver su posición actual sin moverlo.

#### Scenario: Orden de llegada
- **GIVEN** tres clientes A, B y C que entran en ese orden
- **WHEN** el controlador admite a una persona
- **THEN** se admite a A y las posiciones de B y C pasan a 1 y 2

#### Scenario: Ingreso repetido
- **GIVEN** un cliente en la posición 5
- **WHEN** invoca otra vez el `join` del mismo evento, también desde otra sesión
- **THEN** responde HTTP 200 con `position = 5` y la cola no suma una entrada

### Requirement: Consulta de posición y heartbeat
`GET /waiting-room/events/{event_id}/position` SHALL devolver la situación del cliente autenticado (`WAITING` con `position`, `ahead` y `poll_after_ms`; o `ADMITTED`) y SHALL registrar su presencia. Quien no está en la cola SHALL recibir 404 `NOT_IN_QUEUE`. Reconectar con el mismo usuario SHALL recuperar la posición original.

#### Scenario: Reconexión
- **GIVEN** un cliente en la posición 7 que cierra el navegador
- **WHEN** vuelve a consultar su posición, 20 s después y desde otro dispositivo
- **THEN** responde HTTP 200 con la posición que le corresponde en la cola, sin haber perdido su lugar

#### Scenario: Fuera de la cola
- **WHEN** un cliente que nunca entró consulta su posición
- **THEN** responde HTTP 404 con `error.code = "NOT_IN_QUEUE"`

#### Scenario: Espera sugerida con jitter
- **WHEN** dos clientes consultan su posición
- **THEN** `poll_after_ms` es un valor positivo que incluye un *jitter* aleatorio, para no sincronizar las consultas

### Requirement: Salida voluntaria y abandono sin señal
`DELETE /waiting-room/events/{event_id}/position` SHALL quitar al cliente de la cola y responder HTTP 204. El Waiting Room SHALL quitar de la cola a quien no registre presencia durante 60 s, para que los abandonados no traben la fila.

#### Scenario: Salida voluntaria
- **GIVEN** un cliente en la posición 3
- **WHEN** invoca `DELETE /waiting-room/events/{event_id}/position`
- **THEN** responde HTTP 204 y quien estaba en la posición 4 pasa a la 3

#### Scenario: Abandono
- **GIVEN** un cliente en la cola que deja de consultar su posición
- **WHEN** pasan más de 60 s sin presencia
- **THEN** el cliente ya no está en la cola y su `GET` posterior devuelve 404 `NOT_IN_QUEUE`

### Requirement: Límite de consultas por usuario
El Waiting Room SHALL aceptar como máximo una consulta de posición por segundo por usuario y evento; el exceso SHALL responder HTTP 429 `TOO_MANY_REQUESTS` con la cabecera `Retry-After`, sin alterar la posición.

#### Scenario: Consultas demasiado seguidas
- **GIVEN** un cliente que consultó su posición hace menos de un segundo
- **WHEN** vuelve a consultarla
- **THEN** responde HTTP 429 con `error.code = "TOO_MANY_REQUESTS"` y `Retry-After`, y conserva su lugar

### Requirement: Aislamiento por evento y degradación fail closed
Cada evento SHALL tener su propia cola, de modo que la de un evento masivo no afecte a las demás. Si `redis-queue` no está disponible, las operaciones de cola SHALL responder HTTP 503 `QUEUE_UNAVAILABLE` y el servicio SHALL seguir respondiendo `/health` y el JWKS.

#### Scenario: Colas independientes
- **GIVEN** un evento A con 10.000 personas en cola y un evento B con 3
- **WHEN** un cliente consulta su posición en B
- **THEN** responde con una posición calculada solo sobre la cola de B

#### Scenario: redis-queue caído
- **GIVEN** `redis-queue` detenido
- **WHEN** un cliente invoca el `join`
- **THEN** responde HTTP 503 con `error.code = "QUEUE_UNAVAILABLE"` y `GET /health` indica el componente degradado
