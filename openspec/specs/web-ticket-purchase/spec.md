# web-ticket-purchase Specification

## Purpose

Define el recorrido de compra de un cliente en la web demo: retener asientos y zonas, confirmar la orden, seguir el resultado del pago y ver los tickets, respetando los contratos de Ticketing (idempotencia, versión del hold y vencimiento).

## Requirements

### Requirement: Compra restringida al rol cliente
La web SHALL ofrecer la selección y compra de entradas solo a usuarios con rol `client` con sesión, redirigiendo al login a los visitantes y sin mostrar el flujo de compra a `event_owner`.

#### Scenario: Visitante intenta retener
- **GIVEN** un visitante sin sesión en el detalle de un evento
- **WHEN** intenta retener entradas
- **THEN** la web lo redirige al login y, al autenticarse como cliente, vuelve al detalle del evento

#### Scenario: Owner en el detalle de un evento
- **GIVEN** un usuario `event_owner` con sesión
- **WHEN** abre el detalle de un evento
- **THEN** no se muestran los controles de selección ni de compra

### Requirement: Creación del hold
La web SHALL crear el hold con `POST /holds` enviando `event_id`, los `seat_ids` elegidos y las zonas con su cantidad, guardar en la sesión el `hold_id`, la `version`, `held_until` y las etiquetas de lo retenido, y llevar al usuario a la página del hold.

#### Scenario: Hold de asientos y zona
- **GIVEN** un cliente que elige 2 asientos numerados y 3 entradas de una zona
- **WHEN** envía la selección y el Gateway responde 201
- **THEN** la web guarda el hold en la sesión y muestra la página del hold con las etiquetas de los asientos, la zona, la cantidad y el total

#### Scenario: Asiento no disponible
- **WHEN** el Gateway responde 409 `SEAT_UNAVAILABLE`
- **THEN** la web vuelve a la selección con un mensaje claro y la selección previa conservada, sin crear hold en la sesión

#### Scenario: Zona agotada
- **WHEN** el Gateway responde 409 `ZONE_SOLD_OUT`
- **THEN** la web vuelve a la selección indicando que la zona se agotó

#### Scenario: Límite por orden excedido
- **WHEN** el Gateway responde 422 `LIMIT_EXCEEDED`
- **THEN** la web vuelve a la selección indicando el máximo permitido

#### Scenario: Selección vacía
- **WHEN** el cliente envía la selección sin asientos ni zonas
- **THEN** la web informa que debe elegir al menos una entrada y no llama al Gateway

### Requirement: Eventos sin inventario de venta en Ticketing
La web SHALL informar, sin crear hold en la sesión, que un evento todavía no tiene inventario de venta habilitado cuando Ticketing responde 404 `SEAT_NOT_FOUND` o `ZONE_NOT_FOUND`, porque Ticketing solo conoce los eventos sembrados y Catalog no se los transmite en esta etapa.

#### Scenario: Evento publicado en Catalog pero no sembrado
- **GIVEN** un evento publicado en Catalog cuyo inventario no fue sembrado en Ticketing
- **WHEN** un cliente envía la selección y el Gateway responde 404 `SEAT_NOT_FOUND`
- **THEN** la web vuelve al detalle del evento con el mensaje de que la venta aún no está habilitada para ese evento en la demo
- **AND** no guarda ningún hold en la sesión

#### Scenario: Zona no sembrada
- **WHEN** el Gateway responde 404 `ZONE_NOT_FOUND` al retener una zona
- **THEN** la web muestra el mismo mensaje de venta no habilitada

#### Scenario: Evento sembrado
- **GIVEN** un evento cuyo inventario fue sembrado en Ticketing con los mismos identificadores que Catalog
- **WHEN** un cliente retiene asientos del evento
- **THEN** el hold se crea con normalidad

### Requirement: Idempotency-Key estable por intención
La web SHALL generar un UUID v4 al renderizar cada formulario que crea un hold o una orden, enviarlo en un campo oculto y reutilizarlo como `Idempotency-Key` en cualquier reenvío del mismo formulario. SHALL generar una clave nueva cuando el formulario se vuelve a mostrar tras un error de negocio y SHALL conservar la misma cuando el resultado es incierto (falla de transporte o `PAYMENTS_UNAVAILABLE`), porque reintentar con la misma clave no duplica la operación.

#### Scenario: Doble clic en confirmar
- **GIVEN** el formulario de confirmación con su clave oculta
- **WHEN** el usuario lo envía dos veces seguidas
- **THEN** ambas llamadas `POST /orders` llevan la misma `Idempotency-Key`

#### Scenario: Reintento tras un conflicto
- **GIVEN** un `POST /holds` que respondió 409 `SEAT_UNAVAILABLE`
- **WHEN** la web vuelve a mostrar la selección
- **THEN** el nuevo formulario trae una `Idempotency-Key` distinta de la anterior

#### Scenario: Operación en curso
- **WHEN** el Gateway responde 409 `IDEMPOTENCY_IN_PROGRESS` con `Retry-After`
- **THEN** la web indica que la operación sigue en proceso, muestra los segundos de espera y conserva la misma clave en el formulario

#### Scenario: Falla de transporte al crear el hold
- **GIVEN** un `POST /holds` que termina en timeout o error de conexión, de modo que no se sabe si el hold se creó
- **WHEN** la web vuelve a mostrar la selección con una página 503
- **THEN** el formulario conserva la misma `Idempotency-Key` y no se guarda ningún hold en la sesión

#### Scenario: Falla de transporte al confirmar
- **GIVEN** un `POST /orders` que termina en timeout o error de conexión, de modo que no se sabe si la orden se creó
- **WHEN** la web vuelve a mostrar la página del hold con una página 503
- **THEN** el formulario conserva la misma `Idempotency-Key` y el hold sigue en la sesión

#### Scenario: Pagos no disponible
- **WHEN** el Gateway responde 503 `PAYMENTS_UNAVAILABLE` a `POST /orders`
- **THEN** el formulario de confirmación conserva la misma `Idempotency-Key`

### Requirement: Cuenta regresiva y liberación del hold
La web SHALL mostrar el tiempo restante hasta `held_until`, SHALL permitir liberar el hold con `DELETE /holds/{id}` enviando `If-Match` con la versión guardada y, al vencer el tiempo, SHALL indicar que el hold venció y ofrecer volver al evento.

#### Scenario: Liberar el hold
- **GIVEN** un hold activo con versión 1
- **WHEN** el cliente pulsa liberar y el Gateway responde 200
- **THEN** la web borra el hold de la sesión y vuelve al detalle del evento con un aviso

#### Scenario: Versión desactualizada al liberar
- **WHEN** el Gateway responde 409 `STALE_VERSION`
- **THEN** la web informa que el hold cambió y vuelve al detalle del evento

#### Scenario: Hold vencido
- **GIVEN** un hold cuyo `held_until` ya pasó
- **WHEN** el cliente abre la página del hold o confirma y el Gateway responde 409 `HOLD_EXPIRED`
- **THEN** la web borra el hold de la sesión y ofrece volver al evento

### Requirement: Confirmación de la orden y seguimiento del pago
La web SHALL confirmar la compra con `POST /orders` usando el `hold_id` guardado, guardar la orden en la sesión y mostrar su estado consultando `GET /orders/{id}` de forma periódica hasta que el estado sea final (`PAID`, `FAILED`, `EXPIRED` o `FAILED_LATE_PAYMENT`) o se agote un tiempo máximo de espera.

#### Scenario: Pago aprobado
- **GIVEN** una orden creada con 202 en `PENDING_PAYMENT`
- **WHEN** una consulta posterior devuelve `PAID` con tickets
- **THEN** la web deja de consultar y muestra los tickets emitidos

#### Scenario: Pago en proceso
- **GIVEN** una orden que sigue en `PENDING_PAYMENT`
- **WHEN** la web consulta su estado
- **THEN** muestra "pago en proceso" y vuelve a consultar

#### Scenario: Tiempo máximo agotado
- **GIVEN** una orden que sigue en `PENDING_PAYMENT` tras el tiempo máximo de espera
- **WHEN** vence el tiempo de seguimiento
- **THEN** la web deja de consultar, informa que el pago sigue en proceso y ofrece actualizar manualmente

#### Scenario: Pagos no disponible
- **WHEN** el Gateway responde 503 `PAYMENTS_UNAVAILABLE` al confirmar
- **THEN** la web informa que no se pueden aceptar compras en este momento, conserva el hold si sigue vigente y muestra los segundos de `Retry-After`

### Requirement: Resultado de la orden según su estado final
La web SHALL mostrar un mensaje distinto para cada estado final: `PAID` con los tickets; `FAILED` con el motivo informado (`failure_reason`); `EXPIRED` indicando que el tiempo de la reserva venció; y `FAILED_LATE_PAYMENT` indicando que el pago llegó cuando el lugar ya no estaba libre y que será reembolsado.

#### Scenario: Pago rechazado
- **GIVEN** una orden `FAILED` con `failure_reason` `PAYMENT_FAILED`
- **WHEN** la web la muestra
- **THEN** informa que el pago fue rechazado y que los lugares fueron liberados

#### Scenario: Pago tardío sin lugar
- **GIVEN** una orden `FAILED_LATE_PAYMENT`
- **WHEN** la web la muestra
- **THEN** informa que el lugar ya no estaba disponible y que se solicitó el reembolso

### Requirement: Propagación del token de admisión al retener
Cuando un cliente crea un hold (`POST /events/<event_id>/hold`), la web SHALL adjuntar la cabecera `X-Admission-Token` si la sesión de servidor posee un token de admisión vigente para ese `event_id`. Si el Gateway responde HTTP 403 `ADMISSION_REQUIRED`, la web SHALL descartar cualquier token previo de ese evento y redirigir a `/events/<event_id>/waiting-room`.

#### Scenario: Hold en evento con cola envía X-Admission-Token guardado en sesión
- **GIVEN** un `client` autenticado cuya sesión de servidor guarda un `admission_token` vigente para `event_id`
- **WHEN** envía la selección de entradas en `POST /events/<event_id>/hold`
- **THEN** la web llama a `POST /holds` incluyendo la cabecera `X-Admission-Token` con ese token

#### Scenario: Hold rechazado por ADMISSION_REQUIRED redirige a la sala de espera
- **GIVEN** un `client` sin token de admisión o con token vencido para un evento con `requires_queue = true`
- **WHEN** `POST /holds` responde HTTP 403 `ADMISSION_REQUIRED`
- **THEN** la web limpia el token de ese evento en sesión y redirige a `/events/<event_id>/waiting-room`

### Requirement: Mis tickets persistentes desde el historial de órdenes
La vista "Mis tickets" (`/tickets`) SHALL consultar el historial paginado de órdenes del cliente mediante `GET /orders`, complementando los títulos de eventos (`GET /events/{id}` deduplicado, con degradación silenciosa) y etiquetas locales de asientos/zonas cuando existan en sesión, de modo que las compras pagadas y su estado de devolución sobrevivan al cierre e inicio de sesión, sin renderizar códigos QR.

#### Scenario: Mis tickets sobreviven a una nueva sesión tras cerrar sesión
- **GIVEN** un `client` que inicia una sesión nueva (sin historial local de órdenes en sesión) y tiene órdenes `PAID` en `GET /orders`
- **WHEN** abre `/tickets`
- **THEN** la web lista sus órdenes pagadas con el título del evento, detalle de tickets, total y estado/solicitud de devolución

#### Scenario: Cliente sin órdenes en su cuenta
- **GIVEN** un `client` para el cual `GET /orders` devuelve `items` vacío
- **WHEN** abre `/tickets`
- **THEN** la web muestra un estado vacío claro con enlace al catálogo de eventos
