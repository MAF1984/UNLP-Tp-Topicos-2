# Spec Delta

## ADDED Requirements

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

## MODIFIED Requirements

### Requirement: Mensajes en español para los códigos de negocio
La web SHALL traducir los códigos de error de negocio conocidos (incluyendo los errores administrativos `USER_NOT_FOUND`, `LAST_ADMIN_PROTECTED` y `REFUND_INVALID_STATE`) a mensajes claros en español y, para un código desconocido, SHALL mostrar un mensaje genérico en español seguido del detalle original informado por el backend (si lo hay) y el `request_id`.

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

#### Scenario: Código desconocido
- **GIVEN** un error con un código que la web no conoce y el detalle "detalle del backend"
- **WHEN** la web lo muestra
- **THEN** muestra el mensaje genérico en español seguido de "detalle del backend" y el `request_id`

#### Scenario: Código desconocido sin detalle
- **GIVEN** un error con un código que la web no conoce y sin detalle
- **WHEN** la web lo muestra
- **THEN** muestra solo el mensaje genérico en español y el `request_id`
