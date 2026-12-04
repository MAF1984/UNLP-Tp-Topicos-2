# payments-gateway Specification

## Purpose

Define el servicio Payments: creación idempotente de pagos contra una pasarela abstracta con adaptador mock configurable, tratamiento del estado desconocido, reembolsos y publicación de los resultados como eventos.

## Requirements

### Requirement: Creación idempotente de pagos
Cuando Ticketing solicita `POST /payments` con una `Idempotency-Key`, el sistema SHALL crear el pago y responder 201, y ante la misma clave y payload SHALL responder 200 con el pago ya existente sin cobrar de nuevo.

#### Scenario: Pago nuevo
- **WHEN** Ticketing envía `POST /payments` con orden, importe y clave K
- **THEN** Payments responde 201 con el `payment_id` y su estado

#### Scenario: Reintento con la misma clave
- **GIVEN** un pago creado con la clave K
- **WHEN** Ticketing repite la solicitud con la clave K y el mismo payload
- **THEN** Payments responde 200 con el mismo `payment_id`
- **AND** la pasarela recibió un solo cobro

#### Scenario: Misma clave con payload distinto
- **WHEN** Ticketing envía la clave K con un importe distinto
- **THEN** Payments responde 422 con el código `IDEMPOTENCY_KEY_REUSED`

### Requirement: Aprobación y rechazo del mock
Cuando el adaptador mock está configurado en éxito o rechazo, el sistema SHALL llevar el pago a `SUCCEEDED` o `FAILED` y publicar el evento correspondiente.

#### Scenario: Mock en éxito
- **GIVEN** el adaptador mock configurado en éxito
- **WHEN** Ticketing crea un pago
- **THEN** el pago queda `SUCCEEDED`
- **AND** se publica `payments.payment.succeeded.v1`

#### Scenario: Mock en rechazo
- **GIVEN** el adaptador mock configurado en rechazo
- **WHEN** Ticketing crea un pago
- **THEN** el pago queda `FAILED`
- **AND** se publica `payments.payment.failed.v1`

### Requirement: Timeout de la pasarela sin doble cobro
Si la pasarela no responde en 5 segundos, el sistema SHALL dejar el pago en `UNKNOWN`, responder 202 y resolverlo consultando a la pasarela por la clave de idempotencia, sin asumir fallo ni emitir un segundo cobro.

#### Scenario: Mock en timeout
- **GIVEN** el adaptador mock configurado en timeout
- **WHEN** Ticketing crea un pago
- **THEN** Payments responde 202 con el pago en estado `UNKNOWN`
- **AND** no se publica ningún evento de éxito ni de fallo

#### Scenario: Resolución por consulta
- **GIVEN** un pago `UNKNOWN` que la pasarela había aprobado
- **WHEN** Payments consulta a la pasarela con la clave de idempotencia
- **THEN** el pago pasa a `SUCCEEDED` y se publica `payments.payment.succeeded.v1`
- **AND** la pasarela registra un único cobro

### Requirement: Confirmación tardía
Cuando el adaptador mock está configurado en confirmación tardía, el sistema SHALL informar el pago como `PENDING` y publicar el resultado recién al recibir la confirmación, deduplicando confirmaciones repetidas.

#### Scenario: Confirmación posterior
- **GIVEN** el adaptador mock configurado en confirmación tardía
- **WHEN** el pago se crea y luego llega la confirmación
- **THEN** el pago pasa de `PENDING` a `SUCCEEDED` y se publica un solo `payments.payment.succeeded.v1`

#### Scenario: Confirmación repetida
- **GIVEN** un pago ya `SUCCEEDED`
- **WHEN** la misma confirmación llega 5 veces
- **THEN** el estado no cambia y no se publican eventos adicionales

### Requirement: Autenticidad de las confirmaciones
El sistema SHALL rechazar con 401 toda confirmación de la pasarela con firma inválida o fuera de la ventana temporal, sin modificar ningún pago.

#### Scenario: Firma inválida
- **WHEN** llega una confirmación con firma inválida
- **THEN** Payments responde 401
- **AND** ningún pago cambia de estado

### Requirement: Consumo de solicitudes de reembolso
Cuando Payments recibe `payments.refund.requested.v1` con `payment_id` y `refund_id`, el sistema SHALL ejecutar el reembolso del pago `SUCCEEDED` en la pasarela usando `refund_id` como clave de idempotencia, y MUST aplicar el efecto una sola vez aunque el mensaje se entregue repetido.

#### Scenario: Reembolso de un pago exitoso
- **GIVEN** un pago `SUCCEEDED`
- **WHEN** Payments consume `payments.refund.requested.v1` con el `payment_id` y un `refund_id`
- **THEN** la pasarela recibe un único reembolso identificado por `refund_id`
- **AND** el pago pasa a `REFUNDED`

#### Scenario: Mensaje repetido
- **GIVEN** `payments.refund.requested.v1` con un `message_id` y un `refund_id` ya procesados
- **WHEN** el broker lo entrega 3 veces más
- **THEN** la pasarela no recibe reembolsos adicionales
- **AND** no se publican eventos de resultado adicionales

#### Scenario: Mismo refund_id con otro mensaje
- **GIVEN** un `refund_id` ya procesado
- **WHEN** llega un `payments.refund.requested.v1` con distinto `message_id` y el mismo `refund_id`
- **THEN** la pasarela no recibe un segundo reembolso

### Requirement: Publicación del resultado del reembolso
Cuando el reembolso se resuelve, el sistema SHALL publicar mediante Outbox `payments.refund.completed.v1` si tuvo éxito o `payments.refund.failed.v1` con el motivo si no pudo realizarse, ambos con `payment_id` y `refund_id`.

#### Scenario: Reembolso completado
- **GIVEN** un reembolso aceptado por la pasarela
- **WHEN** Payments registra el resultado
- **THEN** se publica `payments.refund.completed.v1` con `payment_id` y `refund_id`

#### Scenario: Pago no reembolsable
- **GIVEN** un pago en estado `FAILED`
- **WHEN** Payments consume `payments.refund.requested.v1` para ese pago
- **THEN** no se invoca a la pasarela
- **AND** se publica `payments.refund.failed.v1` con `payment_id`, `refund_id` y el motivo `PAYMENT_NOT_SUCCEEDED`

#### Scenario: Pago inexistente
- **WHEN** Payments consume `payments.refund.requested.v1` con un `payment_id` desconocido
- **THEN** se publica `payments.refund.failed.v1` con el motivo `PAYMENT_NOT_FOUND`

#### Scenario: Caída antes de publicar
- **GIVEN** un reembolso resuelto y el servicio detenido antes de publicar el resultado
- **WHEN** el servicio se reinicia
- **THEN** el evento de resultado se publica desde el registro pendiente

### Requirement: Consulta de pagos
El sistema SHALL devolver con 200 el estado de un pago existente y 404 `PAYMENT_NOT_FOUND` si no existe.

#### Scenario: Pago inexistente
- **WHEN** se consulta `GET /payments/{payment_id}` con un identificador desconocido
- **THEN** Payments responde 404 con el código `PAYMENT_NOT_FOUND`

### Requirement: Publicación confiable de resultados
El sistema SHALL registrar cada evento de Payments en la misma transacción que el cambio de estado del pago, de modo que no se pierda ningún resultado.

#### Scenario: Caída antes de publicar
- **GIVEN** un pago pasó a `SUCCEEDED` y el servicio se detuvo antes de publicar
- **WHEN** el servicio se reinicia
- **THEN** `payments.payment.succeeded.v1` se publica desde el registro pendiente

### Requirement: Sin datos de tarjeta
El sistema MUST NOT almacenar ni registrar en logs el número de tarjeta (PAN) ni el CVV.

#### Scenario: Revisión de persistencia y logs
- **WHEN** se ejecuta la suite de pagos
- **THEN** ninguna tabla ni registro de log contiene PAN ni CVV
