# ticketing-holds Specification

## Purpose

Define la retención temporal (hold) de asientos numerados y cupos de zonas no numeradas en Ticketing, garantizando que un mismo asiento o cupo nunca se asigne a dos compradores, con vencimiento por TTL y liberación automática.

## Requirements

### Requirement: Hold de asientos numerados
Cuando un cliente autenticado solicita retener uno o más asientos numerados disponibles, el sistema SHALL crear un hold en estado `HELD` con `held_until` igual a la hora actual más 10 minutos y responder 201.

#### Scenario: Hold exitoso de un asiento libre
- **GIVEN** el asiento A-1 del evento E está disponible
- **WHEN** el cliente envía `POST /holds` con el asiento A-1 y una `Idempotency-Key`
- **THEN** el sistema responde 201 con el `hold_id`, el estado `HELD`, `held_until` y la `version` del hold
- **AND** el asiento A-1 deja de figurar como disponible

#### Scenario: Asiento inexistente
- **WHEN** el cliente solicita un asiento que no pertenece al evento
- **THEN** el sistema responde 404 con el código `SEAT_NOT_FOUND`

### Requirement: Unicidad de asiento bajo concurrencia
El sistema SHALL garantizar que un asiento tenga como máximo una asignación activa (`HELD` o `SOLD`) por evento, y MUST responder 409 `SEAT_UNAVAILABLE` a cada solicitud que pierda la competencia, sin reintentarla automáticamente.

#### Scenario: 100 solicitudes concurrentes sobre el mismo asiento
- **GIVEN** el asiento A-1 está disponible
- **WHEN** 100 clientes distintos envían a la vez `POST /holds` para el asiento A-1
- **THEN** exactamente 1 solicitud recibe 201
- **AND** las otras 99 reciben 409 con el código `SEAT_UNAVAILABLE`
- **AND** existe una sola asignación activa para A-1

#### Scenario: Asiento ya vendido
- **GIVEN** el asiento A-1 está en estado `SOLD`
- **WHEN** un cliente solicita un hold sobre A-1
- **THEN** el sistema responde 409 con el código `SEAT_UNAVAILABLE`

#### Scenario: Asiento con hold vencido
- **GIVEN** el asiento A-1 tiene un hold `HELD` con `held_until` en el pasado
- **WHEN** un cliente solicita un hold sobre A-1
- **THEN** el sistema marca el hold anterior como `EXPIRED` y responde 201 con el nuevo hold

### Requirement: Hold por cantidad en zonas no numeradas
Cuando un cliente solicita una cantidad de entradas de una zona con cupo suficiente, el sistema SHALL descontar la cantidad del cupo disponible y crear el hold en la misma operación atómica, respondiendo 201.

#### Scenario: Hold exitoso en zona
- **GIVEN** la zona Z tiene 10 entradas disponibles
- **WHEN** el cliente envía `POST /holds` pidiendo 2 entradas de Z
- **THEN** el sistema responde 201 con el hold en estado `HELD`
- **AND** el cupo disponible de Z pasa a 8

#### Scenario: Zona sin cupo suficiente
- **GIVEN** la zona Z tiene 1 entrada disponible
- **WHEN** un cliente solicita 2 entradas de Z
- **THEN** el sistema responde 409 con el código `ZONE_SOLD_OUT`
- **AND** el cupo disponible de Z no cambia

### Requirement: Sin sobreventa de zonas bajo concurrencia
El sistema SHALL garantizar que la suma de entradas retenidas y vendidas de una zona nunca supere su capacidad, de modo que `capacidad = disponible + retenido + vendido` se cumpla siempre.

#### Scenario: 200 solicitudes sobre una zona de capacidad 50
- **GIVEN** la zona Z tiene capacidad 50 y todo el cupo disponible
- **WHEN** 200 clientes solicitan a la vez 1 entrada de Z
- **THEN** exactamente 50 solicitudes reciben 201
- **AND** las otras 150 reciben 409 con el código `ZONE_SOLD_OUT`
- **AND** el cupo disponible de Z es 0 y se cumple `capacidad = disponible + retenido + vendido`

### Requirement: Límites de cantidad por orden
El sistema SHALL rechazar con 422 y el código `LIMIT_EXCEEDED` todo hold que supere 6 asientos numerados o 8 entradas de zona por orden, sin modificar el inventario.

#### Scenario: Más de 6 asientos
- **WHEN** el cliente solicita 7 asientos numerados en un hold
- **THEN** el sistema responde 422 con el código `LIMIT_EXCEEDED`
- **AND** ningún asiento queda retenido

#### Scenario: Más de 8 entradas de zona
- **WHEN** el cliente solicita 9 entradas de una zona
- **THEN** el sistema responde 422 con el código `LIMIT_EXCEEDED`

### Requirement: Extensión única del hold
Cuando se inicia el pago de un hold vigente, el sistema SHALL extender su `held_until` en 3 minutos por única vez, y MUST rechazar con 409 `HOLD_ALREADY_EXTENDED` toda segunda extensión.

#### Scenario: Primera extensión
- **GIVEN** un hold `HELD` vigente que nunca fue extendido
- **WHEN** el cliente inicia el pago de la orden asociada
- **THEN** `held_until` aumenta en 3 minutos

#### Scenario: Segunda extensión rechazada
- **GIVEN** un hold que ya fue extendido una vez
- **WHEN** se intenta extenderlo otra vez
- **THEN** el sistema responde 409 con el código `HOLD_ALREADY_EXTENDED`
- **AND** `held_until` no cambia

#### Scenario: Extensión de un hold vencido
- **GIVEN** un hold cuyo `held_until` ya pasó
- **WHEN** se intenta extenderlo
- **THEN** el sistema responde 409 con el código `HOLD_EXPIRED`

### Requirement: Expiración de holds
El sistema SHALL considerar sin efecto todo hold con `held_until` vencido, marcarlo `EXPIRED` mediante un proceso periódico y restituir a la zona la cantidad retenida, sin que la corrección dependa de la frecuencia del proceso.

#### Scenario: Restitución de cupo de zona
- **GIVEN** un hold de 2 entradas de la zona Z vencido
- **WHEN** corre el proceso de expiración
- **THEN** el hold pasa a `EXPIRED`
- **AND** el cupo disponible de Z aumenta en 2

#### Scenario: Disponibilidad antes de que corra el proceso
- **GIVEN** un hold de asiento vencido que el proceso aún no marcó
- **WHEN** otro cliente solicita ese asiento
- **THEN** el sistema responde 201 al nuevo cliente

### Requirement: Control de concurrencia optimista en holds
El sistema SHALL rechazar con 409 `STALE_VERSION` toda modificación de un hold cuya `version` informada no coincida con la vigente.

#### Scenario: Liberación y expiración simultáneas
- **GIVEN** un hold en `version` 1
- **WHEN** dos operaciones concurrentes intentan modificarlo con `version` 1
- **THEN** una se aplica y la otra recibe 409 con el código `STALE_VERSION`

### Requirement: Autenticación con el JWT de Identity
Ticketing SHALL validar localmente el JWT ES256 de Identity en cada solicitud de compra (`Authorization: Bearer`), contra el JWKS de Identity, e ignorar los headers `X-User-*`. SHALL exigir `kid` y los claims `sub` (UUID), `role`, `iss=ticketera-identity`, `aud=ticketera-api`, `exp`, `iat` y `jti`, y SHALL admitir solo el rol `client` en las rutas de compra.

#### Scenario: Token inválido o ausente
- **GIVEN** una solicitud sin `Authorization`, o con un token vencido, de otro emisor o audiencia, con `alg` distinto de ES256, con `kid` desconocido, sin un claim obligatorio, con `sub` que no es UUID o con un rol desconocido
- **WHEN** llega a una ruta de compra
- **THEN** el sistema responde 401 con el código `UNAUTHENTICATED`

#### Scenario: Rol que no compra
- **GIVEN** un JWT válido con rol `admin` o `event_owner`
- **WHEN** llega a una ruta de compra
- **THEN** el sistema responde 403 con el código `FORBIDDEN`

#### Scenario: Los headers X-User se ignoran
- **GIVEN** un JWT válido de Alice y headers `X-User-Id` y `X-User-Role` de otro usuario
- **WHEN** Alice crea un hold
- **THEN** el hold pertenece a Alice

#### Scenario: Identity caído
- **GIVEN** que el JWKS de Identity no se puede obtener
- **WHEN** hay claves en caché
- **THEN** el sistema valida con ellas (stale-if-error)
- **WHEN** no hay claves en caché
- **THEN** el sistema responde 503 con el código `IDENTITY_UNAVAILABLE`

### Requirement: Un hold con orden no se libera por el cliente
El sistema SHALL rechazar con 409 y el código `HOLD_HAS_ORDER` el `DELETE /holds/{id}` de un hold que ya tiene una orden asociada, sin modificar el hold, la orden ni el inventario, porque liberar el inventario mientras un pago está en curso permitiría cobrar sin entregar.

#### Scenario: Liberar un hold con una orden creada
- **GIVEN** un hold con una orden `PENDING_PAYMENT` cuyo pago todavía no se resolvió
- **WHEN** el dueño envía `DELETE /holds/{hold_id}` con el `If-Match` de la versión vigente
- **THEN** el sistema responde 409 con el código `HOLD_HAS_ORDER`
- **AND** el hold sigue `HELD` con la misma versión, la orden sigue `PENDING_PAYMENT` y el inventario no cambia

#### Scenario: Liberar un hold sin orden
- **GIVEN** un hold sin orden asociada
- **WHEN** el dueño envía `DELETE /holds/{hold_id}` con la versión vigente
- **THEN** el hold queda `RELEASED` y el inventario se libera

### Requirement: Transiciones válidas de asignación
El sistema SHALL permitir únicamente las transiciones de asignación `HELD`→`SOLD`, `HELD`→`EXPIRED`, `HELD`→`RELEASED` y `SOLD`→`RELEASED`, y MUST rechazar cualquier otra.

#### Scenario: Transición inválida
- **GIVEN** una asignación en estado `EXPIRED`
- **WHEN** se intenta pasarla a `SOLD`
- **THEN** la operación falla y el estado no cambia

### Requirement: Latencia de creación de hold
El sistema SHALL resolver `POST /holds` con p95 menor a 400 ms medido sin la pasarela de pagos.

#### Scenario: Medición de latencia
- **WHEN** se ejecutan holds en la suite de rendimiento del change
- **THEN** el p95 es menor a 400 ms

### Requirement: Un evento cancelado no admite holds nuevos
El servicio Ticketing SHALL rechazar con 409 `EVENT_NOT_ON_SALE`, sin crear hold ni consumir inventario, todo `POST /holds` sobre un evento cuyo `event_sale` esté en `CANCELLED`. Los holds y las órdenes ya existentes SHALL no verse afectados por la cancelación.

#### Scenario: Hold sobre evento cancelado
- **GIVEN** un evento con `event_sale` en `CANCELLED` y un asiento libre
- **WHEN** un cliente envía `POST /holds` sobre ese asiento
- **THEN** responde 409 con `code = "EVENT_NOT_ON_SALE"` y el asiento sigue sin asignación

#### Scenario: Hold previo a la cancelación
- **GIVEN** un cliente con un hold `HELD` vigente y el evento recién cancelado
- **WHEN** el cliente envía `POST /orders` con ese hold
- **THEN** la orden se crea con el flujo normal de pago (los reembolsos por cancelación corresponden al ADR 008)

### Requirement: Los holds no usan ni se guardan en caché
Ticketing SHALL resolver la creación y la liberación de holds consultando siempre PostgreSQL, sin leer disponibilidad cacheada, y SHALL responder `POST /holds` y `DELETE /holds/{hold_id}` con `Cache-Control: no-store`.

#### Scenario: Disponibilidad cacheada desactualizada
- **GIVEN** una entrada de disponibilidad en caché que muestra un asiento libre y ese asiento ya vendido en PostgreSQL
- **WHEN** un cliente envía `POST /holds` sobre ese asiento
- **THEN** responde HTTP 409 con `code = "SEAT_UNAVAILABLE"` y no crea el hold

#### Scenario: Cabecera en la respuesta
- **WHEN** un cliente crea un hold con `POST /holds`
- **THEN** la respuesta HTTP 201 incluye `Cache-Control: no-store`
