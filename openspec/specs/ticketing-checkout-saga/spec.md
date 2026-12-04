# ticketing-checkout-saga Specification

## Purpose

Define cómo Ticketing coordina el pago de una orden con Payments mediante una saga orquestada con Outbox e inbox, incluyendo las compensaciones por pago fallido o tardío, el estado de pago desconocido y la protección con Circuit Breaker.

## Requirements

### Requirement: Confirmación de la orden por pago exitoso
Cuando Ticketing recibe `payments.payment.succeeded.v1` de una orden `PENDING_PAYMENT` con hold vigente, el sistema SHALL pasar el hold a `SOLD`, la orden a `PAID` y emitir los tickets en una misma transacción.

#### Scenario: Pago exitoso a tiempo
- **GIVEN** una orden `PENDING_PAYMENT` con su hold `HELD` vigente
- **WHEN** Ticketing consume `payments.payment.succeeded.v1`
- **THEN** la orden queda `PAID`, el hold `SOLD` y se emite un ticket por asiento o entrada
- **AND** `GET /orders/{order_id}` responde 200 con estado `PAID`

### Requirement: Compensación por pago rechazado
Cuando Ticketing recibe `payments.payment.failed.v1`, el sistema SHALL liberar el hold, restituir el cupo de zona si corresponde y dejar la orden en `FAILED`.

#### Scenario: Pago rechazado
- **GIVEN** una orden `PENDING_PAYMENT` con un hold de 2 entradas de zona
- **WHEN** Ticketing consume `payments.payment.failed.v1`
- **THEN** la orden queda `FAILED` y el hold `RELEASED`
- **AND** el cupo disponible de la zona aumenta en 2

### Requirement: Expiración de orden sin pago
Si el hold vence mientras la orden sigue en `PENDING_PAYMENT` sin resultado de pago, el sistema SHALL pasar la orden a `EXPIRED` y liberar el inventario.

#### Scenario: Vencimiento sin pago
- **GIVEN** una orden `PENDING_PAYMENT` cuyo hold venció
- **WHEN** corre el proceso de expiración
- **THEN** la orden queda `EXPIRED` y el asiento vuelve a estar disponible

### Requirement: Pago tardío con inventario recuperable
Cuando llega un pago exitoso tras vencer el hold y el asiento o cupo sigue libre, el sistema SHALL readquirirlo y confirmar la orden como `PAID`.

#### Scenario: Pago tardío con asiento libre
- **GIVEN** una orden `EXPIRED` cuyo asiento A-1 sigue disponible
- **WHEN** Ticketing consume `payments.payment.succeeded.v1`
- **THEN** el asiento A-1 queda `SOLD` y la orden `PAID`

### Requirement: Reembolso automático por pago tardío
Cuando llega un pago exitoso tras vencer el hold y el asiento o cupo ya no está libre, el sistema SHALL dejar la orden en `FAILED_LATE_PAYMENT` y publicar `payments.refund.requested.v1` mediante Outbox, sin vender dos veces.

#### Scenario: Pago tardío con asiento ya vendido
- **GIVEN** una orden `EXPIRED` cuyo asiento A-1 fue vendido a otro cliente
- **WHEN** Ticketing consume `payments.payment.succeeded.v1` de la orden vencida
- **THEN** la orden queda `FAILED_LATE_PAYMENT`
- **AND** se registra en el Outbox, en la misma transacción, `payments.refund.requested.v1` con el `payment_id` y un `refund_id`
- **AND** el asiento A-1 conserva una única asignación `SOLD`, la del otro cliente

#### Scenario: Evento de pago tardío repetido
- **GIVEN** `payments.payment.succeeded.v1` de una orden ya `FAILED_LATE_PAYMENT`
- **WHEN** el broker lo entrega otra vez
- **THEN** no se registra una segunda solicitud de reembolso

### Requirement: Pago exitoso sobre una orden en estado final
Cuando llega `payments.payment.succeeded.v1` de una orden en un estado final (`PAID`, `FAILED` o `FAILED_LATE_PAYMENT`), el sistema SHALL dejar la orden sin cambios y solicitar un reembolso con `payments.refund.requested.v1` por Outbox y un `refund_id` determinístico, registrando en el log el `order_id` y el `payment_id`, sin ignorar el evento ni lanzar una excepción.

#### Scenario: Pago exitoso sobre una orden fallida
- **GIVEN** una orden `FAILED`
- **WHEN** Ticketing consume `payments.payment.succeeded.v1` con un `payment_id`
- **THEN** la orden sigue `FAILED`
- **AND** se registra en el Outbox `payments.refund.requested.v1` con ese `payment_id` y el `refund_id` derivado del `order_id`
- **AND** el log contiene el `order_id` y el `payment_id`

#### Scenario: Segundo pago exitoso sobre una orden ya pagada
- **GIVEN** una orden `PAID` confirmada por el pago P1
- **WHEN** Ticketing consume `payments.payment.succeeded.v1` de otro pago P2 de la misma orden
- **THEN** la orden sigue `PAID` y el inventario no cambia
- **AND** se registra `payments.refund.requested.v1` con el `payment_id` P2

#### Scenario: Redelivery del pago que pagó la orden
- **GIVEN** una orden `PAID` confirmada por el pago P1
- **WHEN** el broker entrega otra vez `payments.payment.succeeded.v1` del pago P1
- **THEN** no se solicita ningún reembolso y la orden sigue `PAID`

#### Scenario: Pago exitoso sobre una orden con pago tardío ya reembolsado
- **GIVEN** una orden `FAILED_LATE_PAYMENT` con su reembolso ya solicitado
- **WHEN** Ticketing consume `payments.payment.succeeded.v1` de ese pago
- **THEN** la orden sigue `FAILED_LATE_PAYMENT` y no se registra una segunda solicitud (mismo `refund_id`)

### Requirement: Registro del resultado del reembolso
Cuando Ticketing consume `payments.refund.completed.v1` o `payments.refund.failed.v1` de un reembolso que originó, el sistema SHALL registrar únicamente el resultado de ese reembolso, sin modificar el estado de la orden ni del inventario.

#### Scenario: Reembolso completado
- **GIVEN** una orden `FAILED_LATE_PAYMENT` con un reembolso solicitado
- **WHEN** Ticketing consume `payments.refund.completed.v1` con ese `refund_id`
- **THEN** el reembolso queda registrado como completado
- **AND** la orden sigue `FAILED_LATE_PAYMENT` y el inventario no cambia

#### Scenario: Reembolso fallido
- **GIVEN** una orden `FAILED_LATE_PAYMENT` con un reembolso solicitado
- **WHEN** Ticketing consume `payments.refund.failed.v1` con ese `refund_id` y un motivo
- **THEN** el reembolso queda registrado como fallido con el motivo

#### Scenario: Resultado repetido
- **GIVEN** un resultado de reembolso ya registrado
- **WHEN** el broker lo entrega de nuevo
- **THEN** el registro no cambia

### Requirement: Pago en estado desconocido
Mientras Payments informe un pago como `UNKNOWN` y el hold esté dentro de su TTL, el sistema SHALL mantener la orden en `PENDING_PAYMENT` sin liberar el inventario, y MUST responder 202 a la solicitud de compra.

#### Scenario: Timeout de la pasarela
- **GIVEN** el adaptador mock configurado en timeout
- **WHEN** el cliente envía `POST /orders` con un hold vigente
- **THEN** el sistema responde 202 con la orden en `PENDING_PAYMENT`
- **AND** el hold no se libera mientras el pago esté `UNKNOWN` y el TTL no haya vencido

#### Scenario: Resolución posterior dentro del TTL
- **GIVEN** una orden `PENDING_PAYMENT` con pago `UNKNOWN` y hold dentro de su TTL
- **WHEN** Payments resuelve el pago y publica su resultado
- **THEN** la orden pasa a `PAID` o `FAILED` según ese resultado, sin cobro duplicado

#### Scenario: Vencimiento del TTL con pago desconocido
- **GIVEN** una orden `PENDING_PAYMENT` con pago `UNKNOWN` y hold cuyo TTL venció
- **WHEN** corre el proceso de expiración
- **THEN** la orden pasa a `EXPIRED` y el inventario vuelve a estar disponible

#### Scenario: Éxito posterior al vencimiento
- **GIVEN** una orden `EXPIRED` cuyo pago `UNKNOWN` se resuelve después
- **WHEN** Ticketing consume `payments.payment.succeeded.v1`
- **THEN** se aplica el pago tardío: si el asiento o cupo está libre la orden pasa a `PAID`, si no queda `FAILED_LATE_PAYMENT` con reembolso solicitado

### Requirement: Falla transitoria de la llamada a Payments tras persistir la orden
Si la llamada a Payments falla de forma transitoria (timeout, error de conexión, 5xx, 408 o 429) después de persistida la orden, el sistema SHALL mantener la orden en `PENDING_PAYMENT`, responder 202 y dejar que la saga la resuelva por eventos, por reintento acotado o por expiración, sin compensar de inmediato.

#### Scenario: Error de conexión tras crear la orden
- **GIVEN** el circuito cerrado y Payments que falla al recibir la llamada
- **WHEN** el cliente envía `POST /orders` con un hold vigente
- **THEN** el sistema responde 202 con la orden en `PENDING_PAYMENT`
- **AND** el hold no se libera por esa falla

### Requirement: Rechazo definitivo de Payments tras persistir la orden
Si Payments rechaza la solicitud con un error 4xx (salvo 408 y 429) después de persistida la orden, el sistema SHALL pasar la orden a `FAILED` registrando el motivo, liberar el hold con su inventario, registrar `ticketing.order.failed.v1` por Outbox en la misma transacción y no volver a intentar el pago, porque reintentar con la misma clave no cambiaría el resultado.

#### Scenario: Payments rechaza la solicitud
- **GIVEN** una orden `PENDING_PAYMENT` recién persistida con un hold de 2 asientos y 2 entradas de zona
- **WHEN** Payments responde 422 a la creación del pago
- **THEN** la orden queda `FAILED` con el motivo `PAYMENTS_REJECTED` y el detalle `422` más el código recibido
- **AND** el hold queda `RELEASED`, los asientos vuelven a estar disponibles y el cupo de zona se restituye
- **AND** se registra `ticketing.order.failed.v1` con el motivo
- **AND** el reintento acotado no vuelve a llamar a Payments por esa orden

#### Scenario: El hold ya había vencido
- **GIVEN** un rechazo 4xx de Payments que llega cuando el hold ya venció y la expiración ya pasó la orden a `EXPIRED`
- **WHEN** se procesa el rechazo
- **THEN** la orden queda `EXPIRED` (ya estaba resuelta: no pasa a `FAILED`) y el inventario no se libera por segunda vez

### Requirement: Reintento acotado del inicio de pago
Mientras una orden esté `PENDING_PAYMENT` sin pago registrado y con el hold vigente, el sistema SHALL reintentar la creación del pago con la misma clave de idempotencia, con backoff creciente y un máximo de 3 reintentos, respetando el estado del Circuit Breaker.

#### Scenario: Reintento exitoso
- **GIVEN** una orden `PENDING_PAYMENT` sin pago registrado cuya primera llamada a Payments falló
- **WHEN** vence el backoff y Payments responde correctamente
- **THEN** se registra el pago en la orden
- **AND** la pasarela registra un único cobro aunque el pago ya existiera en Payments

#### Scenario: Backoff creciente
- **GIVEN** una orden `PENDING_PAYMENT` sin pago registrado
- **WHEN** fallan los reintentos sucesivos
- **THEN** la espera entre intentos aumenta en cada uno
- **AND** no se realizan más de 3 reintentos después del intento inicial

#### Scenario: Circuit Breaker abierto
- **GIVEN** una orden pendiente de reintento y el circuito abierto
- **WHEN** corresponde ejecutar el reintento
- **THEN** no se llama a Payments y no se consume un intento
- **AND** el reintento se reprograma para cuando termine la apertura

#### Scenario: Hold vencido
- **GIVEN** una orden `PENDING_PAYMENT` sin pago registrado cuyo hold venció
- **WHEN** corresponde ejecutar un reintento
- **THEN** no se llama a Payments
- **AND** la orden queda en manos de la expiración

#### Scenario: Intentos agotados
- **GIVEN** una orden cuyos reintentos se agotaron sin registrar el pago
- **WHEN** vence el TTL del hold
- **THEN** la orden pasa a `EXPIRED` y no se cobra nada

### Requirement: Publicación confiable de eventos
El sistema SHALL registrar cada evento de Ticketing en la misma transacción que el cambio de estado que lo origina, de modo que ningún evento se pierda aunque el proceso se detenga antes de publicarlo.

#### Scenario: Caída entre el commit y la publicación
- **GIVEN** una orden pasó a `PAID` y el servicio se detuvo antes de publicar `ticketing.order.paid.v1`
- **WHEN** el servicio se reinicia
- **THEN** el evento se publica exactamente una vez desde el registro pendiente

### Requirement: Consumo idempotente de eventos
El sistema SHALL aplicar el efecto de un evento recibido una sola vez, deduplicando por `message_id`, aunque el broker lo entregue repetido.

#### Scenario: Evento entregado 3 veces
- **GIVEN** `payments.payment.succeeded.v1` con un `message_id` dado
- **WHEN** el broker lo entrega 3 veces
- **THEN** la orden transiciona una sola vez a `PAID` y se emite un solo juego de tickets

### Requirement: Circuit Breaker hacia Payments
Cuando el Circuit Breaker hacia Payments está abierto, el sistema SHALL responder 503 con `Retry-After` y el código `PAYMENTS_UNAVAILABLE` a todo intento de iniciar un pago, comprobándolo antes de persistir, sin crear la orden, sin consumir la `Idempotency-Key` y sin llamar a Payments.

#### Scenario: Circuito abierto
- **GIVEN** Payments falló lo suficiente para abrir el circuito
- **WHEN** el cliente envía `POST /orders` con un hold vigente
- **THEN** el sistema responde 503 con el código `PAYMENTS_UNAVAILABLE` y `Retry-After`
- **AND** no se crea ninguna orden y no se invoca a Payments

#### Scenario: Holds no quedan colgados
- **GIVEN** el circuito abierto rechazó la compra
- **WHEN** vence el `held_until` del hold
- **THEN** el hold pasa a `EXPIRED` y el inventario vuelve a estar disponible

#### Scenario: Recuperación del circuito
- **GIVEN** el circuito abierto y Payments recuperado
- **WHEN** una solicitud de prueba llega a Payments con éxito
- **THEN** el circuito se cierra y las compras siguientes se aceptan con 202

### Requirement: Eventos versionados de Ticketing
El sistema SHALL publicar los resultados de la orden como `ticketing.order.paid.v1` y `ticketing.order.failed.v1`, con `message_id`, `type`, `version`, `occurred_at` y `trace_id`.

#### Scenario: Evento de orden pagada
- **WHEN** una orden pasa a `PAID`
- **THEN** se publica `ticketing.order.paid.v1` con los campos requeridos
