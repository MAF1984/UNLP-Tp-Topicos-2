# Spec Delta

## ADDED Requirements

### Requirement: Operaciones de catálogo avanzado, órdenes, sala de espera y listado de usuarios
El cliente hacia el Gateway SHALL exponer: `list_admin_users` (`GET /admin/users`), `search_events` (`GET /events/search`), `get_availability` (`GET /events/{id}/availability?include=seats`), `list_orders` (`GET /orders`), `join_waiting_room` (`POST /waiting-room/events/{id}/join`), `get_waiting_room_position` (`GET /waiting-room/events/{id}/position`), `leave_waiting_room` (`DELETE /waiting-room/events/{id}/position`) y `admission_token` opcional en `create_hold` (cabecera `X-Admission-Token`).

#### Scenario: Operaciones de búsqueda, disponibilidad, órdenes y sala de espera van solo al Gateway
- **GIVEN** un cliente HTTP configurado con la URL del Gateway y un access token vigente
- **WHEN** invoca `list_admin_users`, `search_events`, `get_availability`, `list_orders`, `join_waiting_room`, `get_waiting_room_position`, `leave_waiting_room` y `create_hold(..., admission_token="tok")`
- **THEN** todas las llamadas van al Gateway con `X-Request-ID`, envían `Authorization` cuando corresponde y `create_hold` adjunta `X-Admission-Token: tok`

## MODIFIED Requirements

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
