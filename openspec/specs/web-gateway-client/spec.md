# web-gateway-client Specification

## Purpose

Define cómo la web demo se comunica con el API Gateway: único destino de sus llamadas, correlación por `X-Request-ID`, autorización tomada de la sesión y errores de los distintos servicios presentados de forma uniforme al usuario.

## Requirements

### Requirement: El Gateway es el único destino de la web
La web SHALL realizar todas las llamadas al backend exclusivamente contra el API Gateway, desde el servidor, y MUST NOT llamar directamente a Identity, Catalog, Ticketing ni Payments. El navegador SHALL hablar solo con la web.

#### Scenario: Llamadas solo hacia el Gateway
- **GIVEN** la web configurada con la URL del Gateway
- **WHEN** un usuario recorre el listado, el detalle y la compra de un evento
- **THEN** todas las llamadas salientes de la web tienen como destino la URL del Gateway
- **AND** ninguna respuesta HTML ni cabecera enviada al navegador contiene la URL del Gateway ni un token

### Requirement: Propagación de X-Request-ID
La web SHALL generar un `X-Request-ID` por cada request entrante (o reutilizar el recibido si es válido), enviarlo en cada llamada al Gateway, devolverlo en la respuesta y mostrarlo en las páginas de error.

#### Scenario: Request sin identificador previo
- **GIVEN** un request al listado de eventos sin cabecera `X-Request-ID`
- **WHEN** la web atiende el request
- **THEN** genera un identificador, lo envía como `X-Request-ID` en la llamada a `GET /events` del Gateway y lo devuelve en la cabecera de la respuesta

#### Scenario: Página de error con identificador
- **GIVEN** un Gateway que responde 503 `UPSTREAM_UNAVAILABLE`
- **WHEN** el usuario abre el listado de eventos
- **THEN** la web muestra un mensaje de servicio no disponible que incluye el `X-Request-ID` del request

### Requirement: Autorización tomada de la sesión, también en rutas públicas
La web SHALL enviar `Authorization: Bearer <access_token>` al Gateway cuando la sesión tenga un usuario autenticado, incluso en rutas públicas (para que un `event_owner` vea sus borradores), y MUST NOT enviar credenciales cuando no hay sesión.

#### Scenario: Owner consulta el detalle de su borrador
- **GIVEN** un `event_owner` con sesión y un evento propio en `DRAFT`
- **WHEN** abre el detalle del evento
- **THEN** la llamada `GET /events/{id}` al Gateway lleva el header `Authorization` y el evento se muestra

#### Scenario: Visitante sin sesión
- **GIVEN** un visitante sin sesión
- **WHEN** abre el listado de eventos
- **THEN** la llamada a `GET /events` no lleva el header `Authorization`

### Requirement: Normalización de los formatos de error
La web SHALL convertir cualquier respuesta de error o falla de transporte a una estructura única con estado, código, mensaje y `request_id`, aceptando el formato anidado `{"error": {code, message, request_id}}` (Identity, Catalog y Gateway) y el plano `{code, message, request_id}` (Ticketing), y MUST NOT fallar ante un cuerpo que no sea JSON.

#### Scenario: Error con formato anidado
- **GIVEN** una respuesta 409 de Catalog con `{"error": {"code": "SECTION_ALREADY_EXISTS", "message": "...", "request_id": "r1"}}`
- **WHEN** la web la procesa
- **THEN** produce el error normalizado con estado 409, código `SECTION_ALREADY_EXISTS` y `request_id` `r1`

#### Scenario: Error con formato plano
- **GIVEN** una respuesta 409 de Ticketing con `{"code": "SEAT_UNAVAILABLE", "message": "...", "request_id": "r2"}`
- **WHEN** la web la procesa
- **THEN** produce el error normalizado con estado 409, código `SEAT_UNAVAILABLE` y `request_id` `r2`

#### Scenario: Cuerpo no JSON
- **GIVEN** una respuesta 502 con cuerpo HTML
- **WHEN** la web la procesa
- **THEN** produce un error normalizado con estado 502, código `UNEXPECTED_RESPONSE` y el `request_id` propio del request

### Requirement: Timeouts y caída del Gateway
La web SHALL aplicar un timeout explícito a cada llamada al Gateway y, ante timeout o error de conexión, SHALL responder con una página de servicio no disponible (HTTP 503) sin exponer trazas, y MUST NOT reintentar automáticamente operaciones que modifican estado.

#### Scenario: Gateway sin respuesta
- **GIVEN** un Gateway que no responde dentro del timeout
- **WHEN** el usuario envía el formulario de login
- **THEN** la web responde con una página de servicio no disponible (HTTP 503) con el `request_id`
- **AND** no se reintenta la llamada

#### Scenario: Gateway inalcanzable
- **GIVEN** un Gateway que rechaza la conexión
- **WHEN** el usuario abre el listado de eventos
- **THEN** la web responde con una página de servicio no disponible (HTTP 503) con el `request_id`

### Requirement: Mensajes en español para los códigos de negocio
La web SHALL traducir los códigos de error de negocio conocidos (incluyendo los administrativos `USER_NOT_FOUND`, `LAST_ADMIN_PROTECTED`, `REFUND_INVALID_STATE` y los de sala de espera `ADMISSION_REQUIRED`, `QUEUE_UNAVAILABLE`, `NOT_IN_QUEUE`, `QUEUE_NOT_REQUIRED`, `TOO_MANY_REQUESTS`) a mensajes claros en español y, para un código desconocido, SHALL mostrar un mensaje genérico en español seguido del detalle original (si lo hay) y el `request_id`.

#### Scenario: Asiento ya no disponible
- **GIVEN** un error 409 `SEAT_UNAVAILABLE` al crear un hold
- **WHEN** la web lo muestra
- **THEN** el mensaje indica que alguno de los asientos elegidos ya no está disponible y que debe elegir otros

#### Scenario: Protección del último administrador activo
- **GIVEN** un error 409 `LAST_ADMIN_PROTECTED` devuelto por Identity al intentar degradar o deshabilitar a un usuario
- **WHEN** la web lo muestra
- **THEN** el mensaje en español indica que no se puede quitar el rol ni deshabilitar al último administrador activo

#### Scenario: Usuario no encontrado
- **GIVEN** un error 404 `USER_NOT_FOUND` devuelto por Identity al gestionar un usuario por UUID
- **WHEN** la web lo muestra
- **THEN** el mensaje en español indica que no se encontró ningún usuario con ese identificador

#### Scenario: Sala de espera requerida o no disponible
- **GIVEN** un error `ADMISSION_REQUIRED` o `QUEUE_UNAVAILABLE`
- **WHEN** la web lo traduce
- **THEN** devuelve un mensaje claro en español explicando que debe pasar por la sala de espera o que la sala no está disponible temporalmente

#### Scenario: Código desconocido
- **GIVEN** un error con un código que la web no conoce y el detalle "detalle del backend"
- **WHEN** la web lo muestra
- **THEN** muestra el mensaje genérico en español seguido de "detalle del backend" y el `request_id`

#### Scenario: Código desconocido sin detalle
- **GIVEN** un error con un código que la web no conoce y sin detalle
- **WHEN** la web lo muestra
- **THEN** muestra solo el mensaje genérico en español y el `request_id`

### Requirement: Operaciones administrativas a través del Gateway
El cliente hacia el Gateway SHALL exponer operaciones para aprobar devoluciones (`POST /refunds/{refund_id}/approve`), rechazar devoluciones (`POST /refunds/{refund_id}/reject`), cambiar el rol de un usuario (`PATCH /admin/users/{user_id}/role` con `{"role": ...}`) y cambiar el estado activo de un usuario (`PATCH /admin/users/{user_id}/status` con `{"is_active": true|false}`), enviando `Authorization: Bearer <access_token>` y `X-Request-ID` en cada llamada.

#### Scenario: Aprobación y rechazo de devoluciones vía Gateway
- **GIVEN** un administrador autenticado con access token vigente
- **WHEN** el cliente invoca la aprobación o el rechazo de una devolución
- **THEN** envía `POST /refunds/{refund_id}/approve` o `POST /refunds/{refund_id}/reject` al Gateway con `Authorization`, `X-Request-ID` y el payload JSON correspondiente

#### Scenario: Actualización de estado activo de usuario vía Gateway
- **GIVEN** un administrador autenticado con access token vigente
- **WHEN** el cliente actualiza el estado activo de un usuario (`is_active=false`)
- **THEN** envía `PATCH /admin/users/{user_id}/status` al Gateway con cuerpo `{"is_active": false}`, cabecera `Authorization` y `X-Request-ID`

### Requirement: Operaciones de catálogo avanzado, órdenes, sala de espera y listado de usuarios
El cliente hacia el Gateway SHALL exponer: `list_admin_users` (`GET /admin/users`), `search_events` (`GET /events/search`), `get_availability` (`GET /events/{id}/availability?include=seats`), `list_orders` (`GET /orders`), `join_waiting_room` (`POST /waiting-room/events/{id}/join`), `get_waiting_room_position` (`GET /waiting-room/events/{id}/position`), `leave_waiting_room` (`DELETE /waiting-room/events/{id}/position`) y `admission_token` opcional en `create_hold` (cabecera `X-Admission-Token`).

#### Scenario: Operaciones de búsqueda, disponibilidad, órdenes y sala de espera van solo al Gateway
- **GIVEN** un cliente HTTP configurado con la URL del Gateway y un access token vigente
- **WHEN** invoca `list_admin_users`, `search_events`, `get_availability`, `list_orders`, `join_waiting_room`, `get_waiting_room_position`, `leave_waiting_room` y `create_hold(..., admission_token="tok")`
- **THEN** todas las llamadas van al Gateway con `X-Request-ID`, envían `Authorization` cuando corresponde y `create_hold` adjunta `X-Admission-Token: tok`
